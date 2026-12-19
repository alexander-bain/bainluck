import SwiftUI

/// Native Oddly Fun Rodeo screen (`#14973`, `#14919`).
/// Matches the updated `#14919` drawings: statement prompt, context subline,
/// Pure Luck yardstick beside the handicap, 4 website topics, live stock cards,
/// and no prototype footnote.
struct RodeoView14973: View {
    @StateObject private var vm: RodeoViewModel14973
    @StateObject private var cardRatingController: DailyGameCardRatingController15018
    @State private var isConfirmingStartOver = false
    @Environment(\.dynamicTypeSize) private var dynamicTypeSize

    private let ratingDay: String

    init(
        vm: @autoclosure @escaping () -> RodeoViewModel14973 = RodeoViewModel14973(),
        cardRatingController: DailyGameCardRatingController15018? = nil,
        ratingDay: String? = nil
    ) {
        _vm = StateObject(wrappedValue: vm())
        _cardRatingController = StateObject(
            wrappedValue: cardRatingController ?? DailyGameCardRatingController15018()
        )
        self.ratingDay = ratingDay ?? DailyGameBadge625A.pacificDayString()
    }

    var body: some View {
        ScrollViewReader { proxy in
            gameScreen
                .onChange(of: vm.position) { _, _ in
                    proxy.scrollTo("rodeo14973.activeCard", anchor: .top)
                }
        }
    }

    private var gameScreen: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 16) {
                headerSection

                switch vm.phase {
                case .loading:
                    loadingPanel
                case .failed(let message):
                    errorPanel(message: message)
                case .guess, .reveal:
                    statsRow
                    if let card = vm.currentCard {
                        cardPanel(card)
                            .id("rodeo14973.activeCard")
                            .onChange(of: card.id, initial: true) { _, id in
                                vm.recordShownCard(id)
                            }
                    }
                    handicapScorecard
                    if let numbersReadLine = vm.numbersReadLine {
                        Text(numbersReadLine)
                            .font(.footnote)
                            .foregroundStyle(DS.textSecondaryReadable)
                            .fixedSize(horizontal: false, vertical: true)
                            .frame(maxWidth: .infinity, alignment: .leading)
                            .accessibilityIdentifier("rodeo14973.numbersRead")
                    }
                }
            }
            .padding(.horizontal, 16)
            .padding(.vertical, 16)
            .frame(maxWidth: 520, alignment: .leading)
            .frame(maxWidth: .infinity)
        }
        .background(DS.surface.ignoresSafeArea())
        .navigationTitle(RodeoCopy14973.navigationTitle)
        #if os(iOS)
        .navigationBarTitleDisplayMode(.inline)
        #endif
        .onAppear {
            AnalyticsService.trackScreen(name: "rodeo", type: "guess_rodeo")
        }
        .task {
            await vm.loadIfNeeded()
        }
        .confirmationDialog(
            RodeoCopy14973.startOverAlertTitle,
            isPresented: $isConfirmingStartOver,
            titleVisibility: .visible
        ) {
            Button(RodeoCopy14973.startOverConfirm, role: .destructive) {
                vm.startOver()
            }
            Button(RodeoCopy14973.cancel, role: .cancel) {}
        } message: {
            Text(RodeoCopy14973.startOverAlertMessage)
        }
    }

    // MARK: - Header

    private var headerSection: some View {
        VStack(spacing: 6) {
            Text(RodeoCopy14973.title)
                .font(.largeTitle.weight(.black))
                .foregroundStyle(DS.textPrimary)
                .multilineTextAlignment(.center)
                .fixedSize(horizontal: false, vertical: true)

            Text(RodeoCopy14973.subtitle)
                .font(.subheadline)
                .foregroundStyle(DS.textSecondaryReadable)
                .multilineTextAlignment(.center)
                .fixedSize(horizontal: false, vertical: true)

            Text(RodeoCopy14973.quizNote)
                .font(.subheadline.weight(.bold))
                .foregroundStyle(DS.textPrimary)
                .multilineTextAlignment(.center)
                .fixedSize(horizontal: false, vertical: true)
        }
        .frame(maxWidth: .infinity)
    }

    // MARK: - Loading & Error

    private var loadingPanel: some View {
        VStack(spacing: 12) {
            ProgressView()
                .tint(DS.blueReadable)
            Text(RodeoCopy14973.loadingMessage)
                .font(.subheadline.weight(.semibold))
                .foregroundStyle(DS.textSecondaryReadable)
                .multilineTextAlignment(.center)
        }
        .frame(maxWidth: .infinity)
        .padding(24)
        .background(DS.cardBg)
        .clipShape(RoundedRectangle(cornerRadius: 20, style: .continuous))
        .overlay(
            RoundedRectangle(cornerRadius: 20, style: .continuous)
                .stroke(DS.border, lineWidth: 1.5)
        )
        .accessibilityIdentifier("rodeo14973.loading")
    }

    private func errorPanel(message: String) -> some View {
        VStack(alignment: .leading, spacing: 14) {
            Text(message)
                .font(.body.weight(.semibold))
                .foregroundStyle(DS.textPrimary)
                .fixedSize(horizontal: false, vertical: true)

            primaryActionButton(title: RodeoCopy14973.retryButton) {
                Task {
                    await vm.loadBank()
                }
            }
            .accessibilityIdentifier("rodeo14973.retry")
        }
        .padding(16)
        .background(DS.cardBg)
        .clipShape(RoundedRectangle(cornerRadius: 20, style: .continuous))
        .overlay(
            RoundedRectangle(cornerRadius: 20, style: .continuous)
                .stroke(DS.border, lineWidth: 1.5)
        )
        .accessibilityIdentifier("rodeo14973.error")
    }

    // MARK: - Stats

    private var statsRow: some View {
        let handicapValue = vm.handicapScore.map(RodeoRules14919.oneDecimal) ?? RodeoCopy14973.handicapNone
        return ViewThatFits(in: .horizontal) {
            HStack(spacing: 8) {
                statBox(label: RodeoCopy14973.thisRunLabel, value: "\(vm.run)", id: "rodeo14973.stat.run")
                statBox(label: RodeoCopy14973.bestRunLabel, value: "\(vm.best)", id: "rodeo14973.stat.best")
                statBox(label: RodeoCopy14973.handicapLabel, value: handicapValue, id: "rodeo14973.stat.handicap")
            }

            VStack(spacing: 8) {
                statBox(label: RodeoCopy14973.thisRunLabel, value: "\(vm.run)", id: "rodeo14973.stat.run")
                statBox(label: RodeoCopy14973.bestRunLabel, value: "\(vm.best)", id: "rodeo14973.stat.best")
                statBox(label: RodeoCopy14973.handicapLabel, value: handicapValue, id: "rodeo14973.stat.handicap")
            }
        }
    }

    private func statBox(label: String, value: String, id: String) -> some View {
        VStack(alignment: .leading, spacing: 2) {
            Text(label.uppercased())
                .font(.caption.weight(.heavy))
                .foregroundStyle(DS.textSecondaryReadable)
                .fixedSize(horizontal: false, vertical: true)
            Text(value)
                .font(.title2.weight(.black).monospacedDigit())
                .foregroundStyle(DS.textPrimary)
                .fixedSize(horizontal: false, vertical: true)
        }
        .padding(.horizontal, 12)
        .padding(.vertical, 10)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(DS.cardBg)
        .clipShape(RoundedRectangle(cornerRadius: 16, style: .continuous))
        .overlay(
            RoundedRectangle(cornerRadius: 16, style: .continuous)
                .stroke(DS.border, lineWidth: 1.5)
        )
        .accessibilityElement(children: .combine)
        .accessibilityIdentifier(id)
    }

    // MARK: - Active Card

    private func cardPanel(_ card: RodeoCard14919) -> some View {
        VStack(alignment: .leading, spacing: 12) {
            Text(card.topic.rawValue)
                .font(.caption.weight(.bold))
                .foregroundStyle(DS.textPrimary)
                .padding(.horizontal, 10)
                .padding(.vertical, 4)
                .background(DS.trackBg)
                .clipShape(Capsule())
                .overlay(Capsule().stroke(DS.border, lineWidth: 1))
                .fixedSize(horizontal: false, vertical: true)

            Text(card.prompt)
                .font(.title2.weight(.black))
                .foregroundStyle(DS.textPrimary)
                .fixedSize(horizontal: false, vertical: true)
                .accessibilityIdentifier("rodeo14973.cardPrompt")

            if !card.sub.isEmpty {
                Text(card.sub)
                    .font(.subheadline)
                    .foregroundStyle(DS.textSecondaryReadable)
                    .fixedSize(horizontal: false, vertical: true)
                    .accessibilityIdentifier("rodeo14973.cardSub")
            }

            if vm.phase == .reveal, let play = vm.lastPlay, let miss = vm.lastMiss {
                revealSection(cardId: card.id, answer: play.answer, guess: play.guess, miss: miss)
            } else {
                guessSection
            }
        }
        .padding(16)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(DS.cardBg)
        .clipShape(RoundedRectangle(cornerRadius: 20, style: .continuous))
        .overlay(
            RoundedRectangle(cornerRadius: 20, style: .continuous)
                .stroke(DS.border, lineWidth: 1.5)
        )
        .accessibilityIdentifier("rodeo14973.card")
    }

    private var guessSection: some View {
        VStack(alignment: .leading, spacing: 10) {
            Text(RodeoCopy14973.guessPrompt)
                .font(.subheadline.weight(.bold))
                .foregroundStyle(DS.textPrimary)
                .fixedSize(horizontal: false, vertical: true)

            Text("\(vm.guess)%")
                .font(.system(size: 48, weight: .black, design: .rounded).monospacedDigit())
                .foregroundStyle(DS.textPrimary)
                .frame(maxWidth: .infinity, alignment: .center)
                .accessibilityIdentifier("rodeo14973.guessValue")

            PercentSliderStepRow15315(
                value: vm.guess,
                sliderLabel: "Your guess, in percent",
                sliderIdentifier: "rodeo14973.slider",
                stepDownIdentifier: "rodeo14973.stepDown",
                stepUpIdentifier: "rodeo14973.stepUp"
            ) { next in
                vm.setGuess(next)
            }

            ViewThatFits(in: .horizontal) {
                HStack {
                    Text(RodeoCopy14973.sliderLowLabel)
                    Spacer()
                    Text(RodeoCopy14973.sliderMidLabel)
                    Spacer()
                    Text(RodeoCopy14973.sliderHighLabel)
                }
                VStack(alignment: .leading, spacing: 2) {
                    Text(RodeoCopy14973.sliderLowLabel)
                    Text(RodeoCopy14973.sliderMidLabel)
                    Text(RodeoCopy14973.sliderHighLabel)
                }
            }
            .font(.caption.weight(.semibold))
            .foregroundStyle(DS.textSecondaryReadable)

            primaryActionButton(title: RodeoCopy14973.lockButton) {
                vm.lockGuess()
            }
            .accessibilityIdentifier("rodeo14973.lock")
        }
    }

    private func revealSection(cardId: String, answer: Int, guess: Int, miss: Int) -> some View {
        let safe = RodeoRules14919.isSafe(miss)
        let verdictText = safe
            ? RodeoCopy14973.safeVerdict(miss: miss, run: vm.run)
            : RodeoCopy14973.endedVerdict(miss: miss, run: vm.run)
        let accent = safe ? DS.blueReadable : DS.danger

        return VStack(alignment: .leading, spacing: 12) {
            RodeoWindowTrack14973(answer: answer, guess: guess)

            Text(verdictText)
                .font(.headline.weight(.black))
                .foregroundStyle(safe ? DS.textPrimary : DS.danger)
                .fixedSize(horizontal: false, vertical: true)
                .padding(.horizontal, 12)
                .padding(.vertical, 10)
                .frame(maxWidth: .infinity, alignment: .leading)
                .background(
                    (safe ? DS.blueReadable : DS.danger).opacity(0.08),
                    in: RoundedRectangle(cornerRadius: 14, style: .continuous)
                )
                .overlay(
                    RoundedRectangle(cornerRadius: 14, style: .continuous)
                        .stroke(accent, lineWidth: 1.5)
                )
                .accessibilityIdentifier("rodeo14973.verdict")

            primaryActionButton(
                title: safe ? RodeoCopy14973.nextCardButton : RodeoCopy14973.rideAgainButton
            ) {
                vm.advanceToNextCard()
            }
            .accessibilityIdentifier("rodeo14973.next")

            if RodeoCard14919.isServedCardId(cardId) {
                DailyGameCardRatingBar15018(
                    controller: cardRatingController,
                    day: ratingDay,
                    cardId: cardId
                )
            }
        }
    }

    // MARK: - Handicap Scorecard

    private var handicapScorecard: some View {
        VStack(alignment: .leading, spacing: 12) {
            Text(RodeoCopy14973.handicapHeading.uppercased())
                .font(.caption.weight(.heavy))
                .tracking(0.5)
                .foregroundStyle(DS.textSecondaryReadable)
                .fixedSize(horizontal: false, vertical: true)

            if let score = vm.handicapScore {
                Text("\(RodeoCopy14973.handicapSummaryPrefix(counted: vm.countedCards)) \(RodeoRules14919.oneDecimal(score)). \(RodeoCopy14973.handicapSummarySuffix())")
                    .font(.body.weight(.semibold))
                    .foregroundStyle(DS.textPrimary)
                    .fixedSize(horizontal: false, vertical: true)

                if let yardstick = vm.yardstickLine {
                    Text(yardstick)
                        .font(.subheadline.weight(.semibold))
                        .foregroundStyle(DS.textPrimary)
                        .fixedSize(horizontal: false, vertical: true)
                        .padding(12)
                        .frame(maxWidth: .infinity, alignment: .leading)
                        .background(DS.trackBg)
                        .clipShape(RoundedRectangle(cornerRadius: 14, style: .continuous))
                        .overlay(
                            RoundedRectangle(cornerRadius: 14, style: .continuous)
                                .stroke(DS.border, lineWidth: 1)
                        )
                        .accessibilityIdentifier("rodeo14973.yardstick")
                }

                if !vm.insightLines.isEmpty {
                    VStack(alignment: .leading, spacing: 8) {
                        ForEach(vm.insightLines, id: \.self) { line in
                            Text(line)
                                .font(.subheadline.weight(.semibold))
                                .foregroundStyle(DS.textPrimary)
                                .fixedSize(horizontal: false, vertical: true)
                                .padding(12)
                                .frame(maxWidth: .infinity, alignment: .leading)
                                .background(DS.surface)
                                .clipShape(RoundedRectangle(cornerRadius: 14, style: .continuous))
                                .overlay(
                                    RoundedRectangle(cornerRadius: 14, style: .continuous)
                                        .stroke(DS.border, lineWidth: 1)
                                )
                        }
                    }
                    .accessibilityIdentifier("rodeo14973.insights")
                } else {
                    Text(
                        vm.plays.count < RodeoRules14919.minCardsForALean
                            ? RodeoCopy14973.insightsEarlyNote
                            : RodeoCopy14973.insightsNoneYetNote
                    )
                    .font(.subheadline)
                    .foregroundStyle(DS.textSecondaryReadable)
                    .fixedSize(horizontal: false, vertical: true)
                    .accessibilityIdentifier("rodeo14973.noInsight")
                }

                topicBreakdownSection

                Button {
                    isConfirmingStartOver = true
                } label: {
                    Text(RodeoCopy14973.startOverButton)
                        .font(.subheadline.weight(.bold))
                        .foregroundStyle(DS.textPrimary)
                        .multilineTextAlignment(.center)
                        .fixedSize(horizontal: false, vertical: true)
                        .padding(.horizontal, 14)
                        .padding(.vertical, 12)
                        .frame(maxWidth: .infinity, minHeight: 44)
                        .background(DS.cardBg, in: RoundedRectangle(cornerRadius: 14, style: .continuous))
                        .overlay(
                            RoundedRectangle(cornerRadius: 14, style: .continuous)
                                .stroke(DS.border, lineWidth: 1.5)
                        )
                }
                .buttonStyle(.plain)
                .accessibilityIdentifier("rodeo14973.startOver")
            } else {
                Text(RodeoCopy14973.handicapEmpty)
                    .font(.body)
                    .foregroundStyle(DS.textPrimary)
                    .fixedSize(horizontal: false, vertical: true)
            }
        }
        .padding(16)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(DS.cardBg)
        .clipShape(RoundedRectangle(cornerRadius: 20, style: .continuous))
        .overlay(
            RoundedRectangle(cornerRadius: 20, style: .continuous)
                .stroke(DS.border, lineWidth: 1.5)
        )
        .accessibilityIdentifier("rodeo14973.scorecard")
    }

    private var topicBreakdownSection: some View {
        VStack(alignment: .leading, spacing: 6) {
            if !dynamicTypeSize.isAccessibilitySize {
                HStack {
                    Text(RodeoCopy14973.topicHeader.uppercased())
                        .frame(maxWidth: .infinity, alignment: .leading)
                    Text(RodeoCopy14973.cardsHeader.uppercased())
                        .frame(width: 64, alignment: .trailing)
                    Text(RodeoCopy14973.averageMissHeader.uppercased())
                        .frame(width: 110, alignment: .trailing)
                }
                .font(.caption.weight(.heavy))
                .foregroundStyle(DS.textSecondaryReadable)
            }

            ForEach(vm.topicLines, id: \.topic) { line in
                Divider()
                    .background(DS.border)

                if dynamicTypeSize.isAccessibilitySize {
                    let cardWord = line.cards == 1 ? "card" : RodeoCopy14973.cardsHeader.lowercased()
                    VStack(alignment: .leading, spacing: 2) {
                        Text(line.topic.rawValue)
                            .font(.subheadline.weight(.bold))
                            .foregroundStyle(DS.textPrimary)
                            .fixedSize(horizontal: false, vertical: true)
                        Text("\(line.cards) \(cardWord) · \(RodeoCopy14973.averageMissHeader.lowercased()) \(RodeoRules14919.oneDecimal(line.averageMiss))")
                            .font(.subheadline)
                            .foregroundStyle(DS.textSecondaryReadable)
                            .monospacedDigit()
                            .fixedSize(horizontal: false, vertical: true)
                    }
                } else {
                    HStack {
                        Text(line.topic.rawValue)
                            .frame(maxWidth: .infinity, alignment: .leading)
                        Text("\(line.cards)")
                            .monospacedDigit()
                            .frame(width: 64, alignment: .trailing)
                        Text(RodeoRules14919.oneDecimal(line.averageMiss))
                            .monospacedDigit()
                            .fontWeight(.bold)
                            .frame(width: 110, alignment: .trailing)
                    }
                    .font(.subheadline)
                    .foregroundStyle(DS.textPrimary)
                }
            }
        }
    }

    private func primaryActionButton(title: String, action: @escaping () -> Void) -> some View {
        Button(action: action) {
            Text(title)
                .font(.headline.weight(.black))
                .foregroundStyle(Color.white)
                .multilineTextAlignment(.center)
                .fixedSize(horizontal: false, vertical: true)
                .padding(.horizontal, 14)
                .padding(.vertical, 14)
                .frame(maxWidth: .infinity, minHeight: 52)
                .background(DS.blueReadable, in: RoundedRectangle(cornerRadius: 16, style: .continuous))
        }
        .buttonStyle(.plain)
    }
}

/// 0–100% bar showing the ±20 safe window around `answer` plus non-overlapping legend pills.
private struct RodeoWindowTrack14973: View {
    let answer: Int
    let guess: Int

    private var low: Int { max(1, answer - RodeoRules14919.window) }
    private var high: Int { min(99, answer + RodeoRules14919.window) }

    var body: some View {
        VStack(alignment: .leading, spacing: 8) {
            ViewThatFits(in: .horizontal) {
                HStack(spacing: 12) {
                    legendChip(color: DS.blueReadable, text: RodeoCopy14973.worldTrackLabel(answer))
                    legendChip(color: DS.textPrimary, text: RodeoCopy14973.youTrackLabel(guess))
                    Spacer(minLength: 0)
                }

                VStack(alignment: .leading, spacing: 4) {
                    legendChip(color: DS.blueReadable, text: RodeoCopy14973.worldTrackLabel(answer))
                    legendChip(color: DS.textPrimary, text: RodeoCopy14973.youTrackLabel(guess))
                }
            }

            GeometryReader { geo in
                let width = max(1, geo.size.width)
                let lowX = width * CGFloat(low) / 100.0
                let highX = width * CGFloat(high) / 100.0
                let answerX = width * CGFloat(answer) / 100.0
                let guessX = width * CGFloat(guess) / 100.0

                ZStack(alignment: .leading) {
                    Capsule()
                        .fill(DS.trackBg)
                        .frame(height: 14)
                        .overlay(Capsule().stroke(DS.border, lineWidth: 1))

                    RoundedRectangle(cornerRadius: 4, style: .continuous)
                        .fill(DS.blueReadable.opacity(0.18))
                        .frame(width: max(4, highX - lowX), height: 14)
                        .overlay(
                            RoundedRectangle(cornerRadius: 4, style: .continuous)
                                .stroke(DS.blueReadable, lineWidth: 1.5)
                        )
                        .offset(x: lowX)

                    RoundedRectangle(cornerRadius: 2, style: .continuous)
                        .fill(DS.blueReadable)
                        .frame(width: 4, height: 26)
                        .offset(x: min(max(0, answerX - 2), width - 4))

                    RoundedRectangle(cornerRadius: 2, style: .continuous)
                        .fill(DS.textPrimary)
                        .frame(width: 4, height: guess == answer ? 14 : 26)
                        .offset(x: min(max(0, guessX - 2), width - 4))
                }
                .frame(height: 26)
            }
            .frame(height: 26)

            Text(RodeoCopy14973.windowRangeLabel(low: low, high: high))
                .font(.caption.weight(.semibold))
                .foregroundStyle(DS.textSecondaryReadable)
                .fixedSize(horizontal: false, vertical: true)
        }
        .accessibilityElement(children: .combine)
        .accessibilityIdentifier("rodeo14973.track")
    }

    private func legendChip(color: Color, text: String) -> some View {
        HStack(spacing: 6) {
            Circle()
                .fill(color)
                .frame(width: 9, height: 9)
            Text(text)
                .font(.subheadline.weight(.bold).monospacedDigit())
                .foregroundStyle(DS.textPrimary)
                .fixedSize(horizontal: false, vertical: true)
        }
    }
}
