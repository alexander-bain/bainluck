import SwiftUI

struct TasteArenaView: View {
    @Environment(\.accessibilityReduceMotion) private var reduceMotion
    @StateObject private var model = TasteArenaViewModel()
    @Environment(\.dismiss) private var dismiss
    @State private var showOwnerSheet = false
    @State private var showHowItWorks = false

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

                    HStack(alignment: .top, spacing: 8) {
                        Text(
                            (model.wallet?.rateCents ?? 25) > 0
                                ? "Play both cards, pick which one is better, earn \(TasteArenaFormatting.usd(model.wallet?.rateCents ?? 25)) a duel."
                                : "Play both cards, then pick which one belongs higher."
                        )
                            .font(.caption)
                            .foregroundStyle(DS.textSecondaryReadable)
                            .frame(maxWidth: .infinity, alignment: .leading)

                        Button {
                            ReduceMotionSupport.withMotion(.easeOut(duration: 0.2), reduceMotion: reduceMotion) {
                                showHowItWorks.toggle()
                            }
                        } label: {
                            Text(showHowItWorks ? "Hide guide" : "How it works")
                                .font(.caption2.weight(.semibold))
                                .padding(.horizontal, 10)
                                .padding(.vertical, 5)
                                .background(showHowItWorks ? DS.emerald.opacity(0.12) : DS.cardBg, in: Capsule())
                                .overlay(Capsule().stroke(showHowItWorks ? DS.emerald : DS.border, lineWidth: 1))
                                .foregroundStyle(showHowItWorks ? DS.emeraldDark : DS.textSecondaryReadable)
                        }
                        .buttonStyle(.plain)
                        .fixedSize()
                        .accessibilityIdentifier("arena-how-it-works-btn")
                    }

                    if showHowItWorks {
                        howItWorksPanel
                    }

                    if let deck = model.currentDuel?.deck {
                        if deck.mode == "staged_wave",
                           let answered = deck.answeredCards ?? deck.completedCards,
                           let total = deck.totalCards,
                           total > 0 {
                            let unpaired = deck.unpairedCards ?? 0
                            let offeredUnanswered = deck.offeredUnansweredCards ?? 0
                            let suffix = [
                                deck.remainingCards.map { "\($0) pairable" },
                                unpaired > 0 ? "\(unpaired) unpaired" : nil,
                                offeredUnanswered > 0 ? "\(offeredUnanswered) unanswered \(offeredUnanswered == 1 ? "offer" : "offers")" : nil,
                            ].compactMap { $0 }.joined(separator: " · ")
                            VStack(alignment: .leading, spacing: 6) {
                                HStack {
                                    Text(deck.batchLabel)
                                        .font(.caption.weight(.semibold))
                                        .foregroundStyle(DS.textPrimary)
                                    Spacer()
                                    Text("\(answered) of \(total) answered\(suffix.isEmpty ? "" : " · \(suffix)")")
                                        .font(.caption2.weight(.semibold))
                                        .monospacedDigit()
                                        .foregroundStyle(DS.textSecondaryReadable)
                                }
                                GeometryReader { geo in
                                    ZStack(alignment: .leading) {
                                        Capsule().fill(DS.trackBg)
                                        Capsule()
                                            .fill(DS.emerald)
                                            .frame(width: geo.size.width * max(0.04, min(1.0, Double(answered) / Double(total))))
                                            .motionAnimation(.easeOut(duration: 0.3), value: answered, reduceMotion: reduceMotion)
                                    }
                                }
                                .frame(height: 6)
                            }
                            .padding(12)
                            .background(DS.cardBg, in: RoundedRectangle(cornerRadius: 10))
                            .overlay(RoundedRectangle(cornerRadius: 10).stroke(DS.border, lineWidth: 1))
                        } else if deck.mode == "live_pool" {
                            HStack {
                                Text("Open Practice · Live Markets")
                                    .font(.caption2.weight(.semibold))
                                    .padding(.horizontal, 10)
                                    .padding(.vertical, 5)
                                    .background(DS.cardBg, in: Capsule())
                                    .overlay(Capsule().stroke(DS.border, lineWidth: 1))
                                    .foregroundStyle(DS.textSecondaryReadable)
                                Spacer()
                            }
                        }
                    }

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
                    } else if let deck = model.currentDuel?.deck,
                              deck.mode == "practice_exhausted" || (model.freePlayMode && deck.noPairsAvailable == true) {
                        VStack(spacing: 12) {
                            Text("No eligible live market pairs left right now")
                                .font(.headline)
                                .foregroundStyle(DS.textPrimary)
                                .multilineTextAlignment(.center)
                            Text("No fresh pair was found among the markets checked. Check again as new markets arrive.")
                                .font(.subheadline)
                                .foregroundStyle(DS.textSecondaryReadable)
                                .multilineTextAlignment(.center)
                            HStack(spacing: 10) {
                                Button("Check again") {
                                    Task { await model.loadNextDuel(freePlay: true) }
                                }
                                .buttonStyle(.borderedProminent)
                                .tint(DS.emerald)
                                if model.canGoBack {
                                    Button("Back") {
                                        Task { await model.goBackToPreviousDuel() }
                                    }
                                    .buttonStyle(.bordered)
                                }
                            }
                        }
                        .padding(20)
                        .frame(maxWidth: .infinity)
                        .background(DS.cardBg, in: RoundedRectangle(cornerRadius: 10))
                        .overlay(RoundedRectangle(cornerRadius: 10).stroke(DS.border, lineWidth: 1))
                    } else if let deck = model.currentDuel?.deck, deck.waveComplete && !model.freePlayMode {
                        VStack(spacing: 12) {
                            Text("\(deck.waveLabel ?? "Wave") complete!")
                                .font(.headline)
                                .foregroundStyle(DS.textPrimary)
                            Text(
                                deck.totalCards.map { "You answered all \($0) staged cards in this wave." }
                                    ?? "You answered every staged card in this wave."
                            )
                            .font(.subheadline)
                            .foregroundStyle(DS.textSecondaryReadable)
                            .multilineTextAlignment(.center)
                            Text("Tap Check for new wave to look for the next staged wave — or practice on live markets in the meantime.")
                                .font(.caption)
                                .foregroundStyle(DS.textSecondaryReadable)
                                .multilineTextAlignment(.center)
                            VStack(spacing: 8) {
                                Button(model.loadingNext ? "Checking…" : "Check for new wave") {
                                    Task { await model.loadNextDuel(freePlay: false) }
                                }
                                .buttonStyle(.borderedProminent)
                                .tint(DS.emerald)
                                .disabled(model.loadingNext)
                                .accessibilityIdentifier("wave-complete-check-new-btn")
                                HStack(spacing: 10) {
                                    Button("Practice on live markets") {
                                        Task { await model.startFreePlay() }
                                    }
                                    .buttonStyle(.bordered)
                                    .disabled(model.loadingNext)
                                    if model.canGoBack {
                                        Button("Back") {
                                            Task { await model.goBackToPreviousDuel() }
                                        }
                                        .buttonStyle(.bordered)
                                    }
                                }
                            }
                        }
                        .padding(20)
                        .frame(maxWidth: .infinity)
                        .background(DS.cardBg, in: RoundedRectangle(cornerRadius: 10))
                        .overlay(RoundedRectangle(cornerRadius: 10).stroke(DS.border, lineWidth: 1))
                    } else if let deck = model.currentDuel?.deck,
                              (deck.mode == "no_pairs_left" || deck.noPairsAvailable == true) && !model.freePlayMode {
                        let answered = deck.answeredCards ?? deck.completedCards ?? 0
                        let total = deck.totalCards ?? 0
                        let unpaired = deck.unpairedCards ?? 0
                        let offeredUnanswered = deck.offeredUnansweredCards ?? 0
                        VStack(spacing: 12) {
                            Text("No compatible pairs left in \(deck.waveLabel ?? "this wave")")
                                .font(.headline)
                                .foregroundStyle(DS.textPrimary)
                                .multilineTextAlignment(.center)
                            Text("\(answered) of \(total) cards answered.")
                                .font(.subheadline)
                                .monospacedDigit()
                                .foregroundStyle(DS.textSecondaryReadable)
                            if unpaired > 0 || offeredUnanswered > 0 {
                                let parts = [
                                    unpaired > 0 ? "\(unpaired) left without a partner — finish single cards in Classic Inbox." : nil,
                                    offeredUnanswered > 0 ? "\(offeredUnanswered) previously offered without a saved answer (may not have reached your screen)." : nil,
                                ].compactMap { $0 }.joined(separator: " ")
                                Text(parts)
                                    .font(.caption)
                                    .foregroundStyle(DS.textSecondaryReadable)
                                    .multilineTextAlignment(.center)
                            }
                            HStack(spacing: 10) {
                                Button("Practice on live markets") {
                                    Task { await model.startFreePlay() }
                                }
                                .buttonStyle(.borderedProminent)
                                .tint(DS.emerald)
                                if model.canGoBack {
                                    Button("Back") {
                                        Task { await model.goBackToPreviousDuel() }
                                    }
                                    .buttonStyle(.bordered)
                                }
                            }
                        }
                        .padding(20)
                        .frame(maxWidth: .infinity)
                        .background(DS.cardBg, in: RoundedRectangle(cornerRadius: 10))
                        .overlay(RoundedRectangle(cornerRadius: 10).stroke(DS.border, lineWidth: 1))
                    } else if let duel = model.currentDuel, !duel.duelId.hasPrefix("stop_") {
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
                    Button("Done") {
                        model.screenClosed()
                        dismiss()
                    }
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
            .onAppear {
                AnalyticsService.trackScreen(name: "taste_arena", type: "labeling")
            }
            .onDisappear { model.screenClosed() }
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

    private var howItWorksPanel: some View {
        VStack(alignment: .leading, spacing: 10) {
            HStack {
                Text("How Taste Arena works")
                    .font(.subheadline.weight(.semibold))
                    .foregroundStyle(DS.textPrimary)
                Spacer()
                Button {
                    ReduceMotionSupport.withMotion(.easeOut(duration: 0.2), reduceMotion: reduceMotion) {
                        showHowItWorks = false
                    }
                } label: {
                    Text("Got it")
                        .font(.caption2.weight(.semibold))
                        .padding(.horizontal, 10)
                        .padding(.vertical, 4)
                        .background(DS.trackBg, in: Capsule())
                        .overlay(Capsule().stroke(DS.border, lineWidth: 1))
                        .foregroundStyle(DS.textSecondaryReadable)
                }
                .buttonStyle(.plain)
            }

            howItWorksStep(
                number: "1",
                title: "Play both cards first:",
                body: "Lock in your real guess on Card A and Card B so you feel whether each card is fun, clear, or too obvious before judging."
            )
            howItWorksStep(
                number: "2",
                title: "Pick which card belongs higher:",
                body: "Choose Card A, Card B, Both were great, or Skip both (plus optional quick flags). Winning cards promote into Discover, Rodeo, and Daily; duds get filtered out."
            )
            howItWorksStep(
                number: "3",
                title: "Waves, Live Practice & Rewards:",
                body: "Staged waves are finite blind 100-card sets. Once a wave finishes, Practice on live markets deals fresh live pairs while the next wave is prepared. Helpers earn per duel in their wallet, and every round grows your Oracle companion."
            )
        }
        .padding(14)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(DS.cardBg, in: RoundedRectangle(cornerRadius: 10))
        .overlay(RoundedRectangle(cornerRadius: 10).stroke(DS.border, lineWidth: 1))
        .accessibilityIdentifier("arena-how-it-works-panel")
    }

    private func howItWorksStep(number: String, title: String, body: String) -> some View {
        HStack(alignment: .top, spacing: 10) {
            Text(number)
                .font(.caption2.weight(.bold))
                .monospacedDigit()
                .frame(width: 20, height: 20)
                .background(DS.emerald.opacity(0.14), in: Circle())
                .foregroundStyle(DS.emeraldDark)
            (Text(title).fontWeight(.semibold).foregroundColor(DS.textPrimary) + Text(" \(body)").foregroundColor(DS.textSecondaryReadable))
                .font(.caption)
                .fixedSize(horizontal: false, vertical: true)
        }
    }

    private func categoryEmoji(for category: String) -> String {
        let c = category.lowercased()
        if c.contains("nba") || c.contains("basket") { return "🏀" }
        if c.contains("nfl") || c.contains("foot") { return "🏈" }
        if c.contains("mlb") || c.contains("base") { return "⚾" }
        if c.contains("golf") || c.contains("masters") { return "⛳" }
        if c.contains("soccer") || c.contains("cup") { return "⚽" }
        if c.contains("mma") || c.contains("ufc") { return "🥊" }
        if c.contains("politic") || c.contains("elect") { return "🏛️" }
        if c.contains("econ") || c.contains("fed") || c.contains("rate") { return "📈" }
        if c.contains("entertain") || c.contains("oscar") || c.contains("film") { return "🎬" }
        if c.contains("weather") { return "🌤️" }
        if c.contains("tech") { return "⚡" }
        return "🍀"
    }

    private func categoryTopColor(for category: String) -> Color {
        let c = category.lowercased()
        if c.contains("econ") || c.contains("fed") { return DS.emerald }
        if c.contains("entertain") || c.contains("oscar") { return DS.amber }
        if c.contains("weather") { return DS.kalshiGreen }
        return DS.purple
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
        let isHit = (accuracyPts ?? 99) <= 10
        let leaderPct = revealedOptions?.map(\.pct).max() ?? 0
        let isVersus = !card.isBinary && card.options.count == 2

        return VStack(alignment: .leading, spacing: 12) {
            HStack {
                HStack(spacing: 5) {
                    Text(categoryEmoji(for: card.category))
                        .font(.caption2)
                    Text(card.category.uppercased())
                        .font(.system(size: 10, weight: .semibold))
                        .foregroundStyle(DS.textPrimary)
                }
                .padding(.horizontal, 8)
                .padding(.vertical, 3)
                .background(DS.trackBg, in: RoundedRectangle(cornerRadius: 6))

                Text("CARD \(side)")
                    .font(.system(size: 10, weight: .semibold))
                    .padding(.horizontal, 6)
                    .padding(.vertical, 3)
                    .background(DS.trackBg, in: RoundedRectangle(cornerRadius: 6))
                    .foregroundStyle(DS.textSecondaryReadable)

                Spacer()
                Text(card.dateLine)
                    .font(.caption2)
                    .foregroundStyle(DS.textSecondaryReadable)
            }

            Text(card.title)
                .font(.headline)
                .foregroundStyle(DS.textPrimary)

            if card.isBinary {
                if !isRevealed {
                    VStack(alignment: .leading, spacing: 8) {
                        Text("TAP YOUR CALL FOR YES")
                            .font(.system(size: 10, weight: .semibold))
                            .foregroundStyle(DS.textSecondaryReadable)
                        HStack(spacing: 6) {
                            ForEach(TasteArenaFormatting.binaryGuessChips, id: \.self) { pct in
                                let selected = guess == .percent(pct)
                                Button {
                                    onGuess(.percent(pct))
                                } label: {
                                    Text("\(pct)%")
                                        .font(.caption.weight(.bold))
                                        .monospacedDigit()
                                        .frame(maxWidth: .infinity, minHeight: 42)
                                        .background(selected ? DS.textPrimary : DS.cardBg, in: Capsule())
                                        .overlay(
                                            Capsule().stroke(selected ? DS.textPrimary : DS.border, lineWidth: 2)
                                        )
                                        .foregroundStyle(selected ? Color.white : DS.textPrimary)
                                }
                                .buttonStyle(.plain)
                                .disabled(model.submitting || model.loadingNext || model.undoing)
                            }
                        }
                        HStack(spacing: 8) {
                            Text("FINE-TUNE")
                                .font(.system(size: 10, weight: .semibold))
                                .foregroundStyle(DS.textSecondaryReadable)
                            Slider(
                                value: Binding(
                                    get: {
                                        if case let .percent(val) = guess { return Double(max(1, min(99, val))) }
                                        return 50
                                    },
                                    set: { onGuess(.percent(Int($0.rounded()))) }
                                ),
                                in: 1...99,
                                step: 1
                            )
                            .tint(DS.emerald)
                            .disabled(model.submitting || model.loadingNext || model.undoing)
                            Text({
                                if case let .percent(val) = guess { return "\(val)%" }
                                return "—"
                            }())
                            .font(.caption.weight(.bold))
                            .monospacedDigit()
                            .frame(width: 34, alignment: .trailing)
                            .foregroundStyle(DS.textPrimary)
                        }
                    }
                } else if let actualPct {
                    VStack(alignment: .leading, spacing: 8) {
                        HStack(spacing: 8) {
                            Image(systemName: isHit ? "checkmark.circle.fill" : "xmark.circle.fill")
                                .foregroundStyle(isHit ? DS.emerald : DS.danger)
                            Text("\(actualPct)%")
                                .font(.title.bold())
                                .monospacedDigit()
                                .foregroundStyle(DS.textPrimary)
                            Text("chance Yes")
                                .font(.caption.weight(.semibold))
                                .foregroundStyle(DS.textSecondaryReadable)
                            Spacer()
                            if let pts = accuracyPts {
                                let label = pts <= 10 ? "Spot on" : pts <= 20 ? "Close" : "Plot twist"
                                Text("\(label) · \(pts) pts off")
                                    .font(.caption2.weight(.semibold))
                                    .monospacedDigit()
                                    .padding(.horizontal, 8)
                                    .padding(.vertical, 3)
                                    .background((isHit ? DS.kalshiGreen : DS.amber).opacity(0.15), in: Capsule())
                                    .foregroundStyle(isHit ? DS.kalshiGreen : DS.amber)
                            }
                        }

                        VStack(spacing: 4) {
                            HStack {
                                Text("Yes \(actualPct)%")
                                    .foregroundStyle(DS.emeraldDark)
                                Spacer()
                                Text("No \(max(0, 100 - actualPct))%")
                                    .foregroundStyle(DS.textSecondaryReadable)
                            }
                            .font(.caption2.weight(.semibold))
                            .monospacedDigit()

                            GeometryReader { geo in
                                HStack(spacing: 2) {
                                    Capsule()
                                        .fill(DS.emerald)
                                        .frame(width: geo.size.width * max(0.03, min(0.97, Double(actualPct) / 100.0)))
                                    Capsule()
                                        .fill(DS.trackBg)
                                }
                                .motionAnimation(.easeOut(duration: 0.4), value: actualPct, reduceMotion: reduceMotion)
                            }
                            .frame(height: 10)
                        }

                        if let revealLine {
                            Text(revealLine)
                                .font(.caption)
                                .foregroundStyle(DS.textSecondaryReadable)
                        }
                    }
                }
            } else if !isRevealed {
                VStack(spacing: 8) {
                    Text(isVersus ? "TAP THE MORE LIKELY OUTCOME" : "TAP THE FAVORITE")
                        .font(.system(size: 10, weight: .semibold))
                        .foregroundStyle(DS.textSecondaryReadable)
                        .frame(maxWidth: .infinity, alignment: .leading)

                    ForEach(Array(card.options.enumerated()), id: \.offset) { idx, option in
                        if isVersus && idx == 1 {
                            Text("OR")
                                .font(.caption2.weight(.black))
                                .foregroundStyle(DS.textSecondaryReadable)
                        }
                        let pickValue: TasteArenaGuessValue = option.optionId.map { .contender($0) } ?? option.index.map { .optionIndex($0) } ?? .contender(option.label)
                        let selected = guess == pickValue || guess == .contender(option.label)
                        Button {
                            onGuess(pickValue)
                        } label: {
                            HStack(spacing: 10) {
                                Text("\(idx + 1)")
                                    .font(.caption2.weight(.bold))
                                    .monospacedDigit()
                                    .frame(width: 26, height: 26)
                                    .background(selected ? Color.white.opacity(0.2) : DS.trackBg, in: Circle())
                                    .foregroundStyle(selected ? Color.white : DS.textSecondaryReadable)
                                Text(option.label)
                                    .font(.subheadline.weight(.bold))
                                    .multilineTextAlignment(.leading)
                                    .foregroundStyle(selected ? Color.white : DS.textPrimary)
                                Spacer()
                            }
                            .padding(.horizontal, 14)
                            .frame(maxWidth: .infinity, minHeight: 60)
                            .background(selected ? DS.textPrimary : DS.cardBg, in: RoundedRectangle(cornerRadius: 22))
                            .overlay(
                                RoundedRectangle(cornerRadius: 22)
                                    .stroke(selected ? DS.textPrimary : DS.border, lineWidth: 2)
                            )
                        }
                        .buttonStyle(.plain)
                        .disabled(model.submitting || model.loadingNext || model.undoing)
                    }
                }
            } else {
                VStack(spacing: 8) {
                    let rows = revealedOptions ?? []
                    let hasIdMatch: Bool = {
                        if case .contender(let pickedStr) = guess {
                            return rows.contains { $0.optionId == pickedStr }
                        }
                        return false
                    }()
                    ForEach(Array(rows.enumerated()), id: \.offset) { _, revealed in
                        let pct = revealed.pct
                        let isLeader = pct == leaderPct && leaderPct > 0
                        let picked: Bool = {
                            guard let guess else { return false }
                            if hasIdMatch {
                                if case .contender(let pickedStr) = guess {
                                    return revealed.optionId == pickedStr
                                }
                                return false
                            }
                            switch guess {
                            case .optionIndex(let idx):
                                return revealed.index == idx
                            case .contender(let label):
                                return revealed.label == label
                            case .percent:
                                return false
                            }
                        }()
                        ZStack(alignment: .leading) {
                            GeometryReader { geo in
                                RoundedRectangle(cornerRadius: 14)
                                    .fill(isLeader ? DS.emerald.opacity(0.18) : DS.trackBg)
                                    .frame(width: geo.size.width * max(0.05, Double(pct) / 100.0))
                                    .motionAnimation(.easeOut(duration: 0.4), value: pct, reduceMotion: reduceMotion)
                            }
                            HStack(alignment: .top, spacing: 8) {
                                if picked {
                                    Image(systemName: isLeader ? "checkmark.circle.fill" : "xmark.circle.fill")
                                        .foregroundStyle(isLeader ? DS.emerald : DS.danger)
                                }
                                Text(revealed.label)
                                    .font(.caption.weight(.semibold))
                                    .fixedSize(horizontal: false, vertical: true)
                                    .foregroundStyle(DS.textPrimary)
                                Spacer()
                                Text("\(pct)%")
                                    .font(.subheadline.weight(.bold))
                                    .monospacedDigit()
                                    .foregroundStyle(DS.textPrimary)
                            }
                            .padding(.horizontal, 12)
                            .padding(.vertical, 10)
                        }
                        .background(DS.cardBg, in: RoundedRectangle(cornerRadius: 14))
                        .overlay(
                            RoundedRectangle(cornerRadius: 14)
                                .stroke(isLeader ? DS.emerald.opacity(0.45) : DS.border, lineWidth: 1)
                        )
                    }
                    if let revealLine {
                        Text(revealLine)
                            .font(.caption)
                            .foregroundStyle(DS.textSecondaryReadable)
                            .frame(maxWidth: .infinity, alignment: .leading)
                    }
                }
            }
        }
        .padding(14)
        .background(DS.cardBg, in: RoundedRectangle(cornerRadius: 10))
        .overlay(alignment: .top) {
            Rectangle()
                .fill(categoryTopColor(for: card.category))
                .frame(height: 2)
                .clipShape(RoundedRectangle(cornerRadius: 10))
        }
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
                    .disabled(model.submitting || model.loadingNext || model.undoing || verdictLocked)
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
                        .disabled(model.submitting || model.loadingNext || model.undoing || verdictLocked)
                    }
                }
            }

            if model.turnResult != nil {
                Button {
                    Task { await model.loadNextDuel() }
                } label: {
                    Text(model.loadingNext ? "Dealing…" : "Next duel →")
                        .font(.subheadline.weight(.semibold))
                        .frame(maxWidth: .infinity, minHeight: 44)
                        .background(DS.emerald, in: RoundedRectangle(cornerRadius: 8))
                        .foregroundStyle(Color.white)
                }
                .buttonStyle(.plain)
                .disabled(model.submitting || model.loadingNext || model.undoing)
                .opacity((model.submitting || model.loadingNext || model.undoing) ? 0.5 : 1.0)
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
