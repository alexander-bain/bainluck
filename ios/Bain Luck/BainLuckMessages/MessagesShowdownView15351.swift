import Messages
import SwiftUI
import UIKit
#if DEBUG && canImport(Bain_Luck) && !BAINLUCK_MESSAGES_EXTENSION
@testable import Bain_Luck
#endif

private extension View {
    /// Suppresses the automatic iOS 26+ Liquid Glass top scroll-edge blur when no translucent
    /// navigation bar sits above the Messages extension's `ScrollView`.
    @ViewBuilder
    func disableTopScrollEdgeBlur15351() -> some View {
        if #available(iOS 26.0, macOS 26.0, *) {
            self.scrollEdgeEffectHidden(true, for: .top)
        } else {
            self
        }
    }
}

/// Root SwiftUI surface for `BainLuckMessages` (#15351), sharing scoring, dealing,
/// copy, and standings directly with the main app's `#15350` / `#14919` code.
struct MessagesShowdownView15351: View {
    @ObservedObject var coordinator: MessagesShowdownCoordinator15351

    var body: some View {
        ZStack {
            DS.surface.ignoresSafeArea()
            if !coordinator.isExtensionEnabled {
                pausedPanel
            } else if let roundVM = coordinator.activeRoundViewModel {
                MessagesShowdownActiveRoundView15351(
                    coordinator: coordinator,
                    vm: roundVM
                )
            } else {
                launcherPanel
            }
        }
        .preferredColorScheme(.light)
    }

    private var pausedPanel: some View {
        VStack(alignment: .leading, spacing: 10) {
            Text(MessagesShowdownBubbleBuilder15351.bubbleTitle)
                .font(.headline.weight(.heavy))
                .foregroundStyle(DS.textPrimary)
                .fixedSize(horizontal: false, vertical: true)
            Text("Oddly Fun Showdown is paused in Messages right now.")
                .font(.subheadline)
                .foregroundStyle(DS.textSecondaryReadable)
                .fixedSize(horizontal: false, vertical: true)
            Text("You can still play anytime on bainluck.com/guess.")
                .font(.footnote.weight(.semibold))
                .foregroundStyle(DS.textSecondaryReadable)
                .fixedSize(horizontal: false, vertical: true)
        }
        .padding(18)
        .frame(maxWidth: 520, alignment: .leading)
        .background(DS.cardBg)
        .clipShape(RoundedRectangle(cornerRadius: 20, style: .continuous))
        .overlay(RoundedRectangle(cornerRadius: 20, style: .continuous).stroke(DS.border, lineWidth: 1.5))
        .padding(16)
        .accessibilityIdentifier("messagesShowdown15351.paused")
    }

    private var launcherPanel: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 14) {
                VStack(alignment: .leading, spacing: 10) {
                    Text(MessagesShowdownBubbleBuilder15351.bubbleTitle)
                        .font(.title3.weight(.heavy))
                        .foregroundStyle(DS.textPrimary)
                        .fixedSize(horizontal: false, vertical: true)

                    Text(ShowdownCopy14973.cardRuleLine)
                        .font(.subheadline)
                        .foregroundStyle(DS.textSecondaryReadable)
                        .fixedSize(horizontal: false, vertical: true)

                    Text(ShowdownCopy14973.quizNote)
                        .font(.footnote.weight(.bold))
                        .foregroundStyle(DS.textPrimary)
                        .fixedSize(horizontal: false, vertical: true)

                    if let error = coordinator.createErrorMessage {
                        Text(error)
                            .font(.subheadline.weight(.semibold))
                            .foregroundStyle(Color.red)
                            .fixedSize(horizontal: false, vertical: true)
                            .accessibilityIdentifier("messagesShowdown15351.createError")
                    }

                    Button {
                        Task { await coordinator.startNewRound() }
                    } label: {
                        HStack(spacing: 8) {
                            if coordinator.isCreatingRound {
                                ProgressView()
                                    .tint(.white)
                            }
                            Text(
                                coordinator.isCreatingRound
                                    ? ShowdownLinkCopy15350.startingLinkRoundButton
                                    : "Play 10 cards"
                            )
                            .font(.headline.weight(.bold))
                        }
                        .foregroundStyle(.white)
                        .frame(maxWidth: .infinity)
                        .padding(.vertical, 13)
                        .background(DS.blueReadable)
                        .clipShape(RoundedRectangle(cornerRadius: 14, style: .continuous))
                    }
                    .buttonStyle(.plain)
                    .disabled(coordinator.isCreatingRound)
                    .accessibilityIdentifier("messagesShowdown15351.playCTA")
                }
                .padding(16)
                .background(DS.cardBg)
                .clipShape(RoundedRectangle(cornerRadius: 20, style: .continuous))
                .overlay(RoundedRectangle(cornerRadius: 20, style: .continuous).stroke(DS.border, lineWidth: 1.5))

                if !coordinator.recentRounds.isEmpty {
                    recentRoundsSection
                }
            }
            .padding(.horizontal, 16)
            .padding(.vertical, 14)
            .frame(maxWidth: 520, alignment: .leading)
            .frame(maxWidth: .infinity)
        }
        .accessibilityIdentifier("messagesShowdown15351.launcher")
        .disableTopScrollEdgeBlur15351()
    }

    private var recentRoundsSection: some View {
        VStack(alignment: .leading, spacing: 10) {
            Text(ShowdownLinkCopy15350.recentLinkRoundsHeading.uppercased())
                .font(.caption.weight(.heavy))
                .foregroundStyle(DS.textSecondaryReadable)
                .tracking(0.6)

            ForEach(coordinator.recentRounds.prefix(4)) { saved in
                Button {
                    coordinator.openRound(roundCode: saved.roundCode)
                } label: {
                    HStack(alignment: .center, spacing: 10) {
                        VStack(alignment: .leading, spacing: 2) {
                            Text(ShowdownLinkCopy15350.savedRoundStatusTag(saved))
                                .font(.subheadline.weight(.bold))
                                .foregroundStyle(DS.textPrimary)
                            if !saved.lastKnownSeatNames.isEmpty {
                                Text(saved.lastKnownSeatNames.joined(separator: ", "))
                                    .font(.caption)
                                    .foregroundStyle(DS.textSecondaryReadable)
                                    .lineLimit(1)
                            }
                        }
                        Spacer(minLength: 8)
                        Image(systemName: "chevron.right")
                            .font(.caption.weight(.bold))
                            .foregroundStyle(DS.textSecondaryReadable)
                    }
                    .padding(12)
                    .frame(maxWidth: .infinity, alignment: .leading)
                    .background(DS.surface)
                    .clipShape(RoundedRectangle(cornerRadius: 12, style: .continuous))
                }
                .buttonStyle(.plain)
            }
        }
        .padding(16)
        .background(DS.cardBg)
        .clipShape(RoundedRectangle(cornerRadius: 20, style: .continuous))
        .overlay(RoundedRectangle(cornerRadius: 20, style: .continuous).stroke(DS.border, lineWidth: 1.5))
    }
}

/// Renders one active Messages Showdown round driven by shared `ShowdownLinkRoundViewModel15350`.
struct MessagesShowdownActiveRoundView15351: View {
    @ObservedObject var coordinator: MessagesShowdownCoordinator15351
    @ObservedObject var vm: ShowdownLinkRoundViewModel15350
    @Environment(\.dynamicTypeSize) private var dynamicTypeSize
    @State private var copiedWebLink = false

    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 14) {
                topBar

                switch vm.phase {
                case .loading:
                    loadingPanel
                case .failed(let message):
                    errorPanel(message: message)
                case .inviteLanding:
                    inviteLandingPanel
                case .playing:
                    if let card = vm.currentCard {
                        playingPanel(card: card)
                    }
                case .result(let state):
                    resultPanel(state: state)
                }
            }
            .padding(.horizontal, 16)
            .padding(.vertical, 14)
            .frame(maxWidth: 520, alignment: .leading)
            .frame(maxWidth: .infinity)
        }
        .disableTopScrollEdgeBlur15351()
        .task(id: vm.roundCode) {
            await vm.loadIfNeeded()
        }
    }

    private var topBar: some View {
        HStack(spacing: 10) {
            Button {
                coordinator.backToLauncher()
            } label: {
                HStack(spacing: 4) {
                    Image(systemName: "chevron.left")
                        .font(.caption.weight(.bold))
                    Text("All rounds")
                        .font(.subheadline.weight(.bold))
                }
                .foregroundStyle(DS.blueReadable)
            }
            .buttonStyle(.plain)
            Spacer(minLength: 8)
            Text(MessagesShowdownBubbleBuilder15351.bubbleTitle)
                .font(.caption.weight(.heavy))
                .foregroundStyle(DS.textSecondaryReadable)
        }
    }

    private var loadingPanel: some View {
        VStack(spacing: 12) {
            ProgressView()
                .tint(DS.blueReadable)
            Text(ShowdownLinkCopy15350.loadingRoundMessage)
                .font(.subheadline.weight(.semibold))
                .foregroundStyle(DS.textSecondaryReadable)
                .multilineTextAlignment(.center)
                .fixedSize(horizontal: false, vertical: true)
        }
        .frame(maxWidth: .infinity)
        .padding(24)
        .background(DS.cardBg)
        .clipShape(RoundedRectangle(cornerRadius: 20, style: .continuous))
        .overlay(RoundedRectangle(cornerRadius: 20, style: .continuous).stroke(DS.border, lineWidth: 1.5))
    }

    private func errorPanel(message: String) -> some View {
        VStack(alignment: .leading, spacing: 12) {
            Text(message)
                .font(.body.weight(.semibold))
                .foregroundStyle(DS.textPrimary)
                .fixedSize(horizontal: false, vertical: true)

            primaryButton(title: ShowdownLinkCopy15350.tryAgainButton) {
                Task { await vm.loadRound(roundCode: vm.roundCode) }
            }

            secondaryButton(title: ShowdownLinkCopy15350.startYourOwnButton) {
                Task { await coordinator.startNewRound() }
            }
        }
        .padding(16)
        .background(DS.cardBg)
        .clipShape(RoundedRectangle(cornerRadius: 20, style: .continuous))
        .overlay(RoundedRectangle(cornerRadius: 20, style: .continuous).stroke(DS.border, lineWidth: 1.5))
    }

    private var inviteLandingPanel: some View {
        VStack(alignment: .leading, spacing: 14) {
            Text(ShowdownLinkCopy15350.invitedTitle)
                .font(.title2.weight(.heavy))
                .foregroundStyle(DS.textPrimary)
                .fixedSize(horizontal: false, vertical: true)

            Text(ShowdownLinkCopy15350.invitedSubtitle)
                .font(.subheadline)
                .foregroundStyle(DS.textPrimary)
                .fixedSize(horizontal: false, vertical: true)

            if !vm.finishedSeatNames.isEmpty {
                VStack(alignment: .leading, spacing: 6) {
                    Text(ShowdownLinkCopy15350.alreadyFinishedHeading.uppercased())
                        .font(.caption.weight(.heavy))
                        .foregroundStyle(DS.textSecondaryReadable)
                        .tracking(0.5)
                    ForEach(Array(vm.finishedSeatNames.enumerated()), id: \.offset) { idx, name in
                        Text("\(idx + 1). \(name)")
                            .font(.subheadline.weight(.bold))
                            .foregroundStyle(DS.textPrimary)
                    }
                }
                .padding(12)
                .frame(maxWidth: .infinity, alignment: .leading)
                .background(DS.surface)
                .clipShape(RoundedRectangle(cornerRadius: 14, style: .continuous))
                .overlay(RoundedRectangle(cornerRadius: 14, style: .continuous).stroke(DS.border, lineWidth: 1))
            }

            if let startingChances = vm.twoPlayerStartingChances {
                VStack(alignment: .leading, spacing: 6) {
                    Text("STARTING WIN CHANCE")
                        .font(.caption.weight(.heavy))
                        .foregroundStyle(DS.textSecondaryReadable)
                        .tracking(0.5)
                    ForEach(Array(startingChances.enumerated()), id: \.offset) { _, row in
                        HStack {
                            Text(row.name)
                                .font(.subheadline.weight(.bold))
                                .foregroundStyle(row.isLuck ? DS.textSecondaryReadable : DS.textPrimary)
                            Spacer(minLength: 8)
                            Text("\(row.percent)%")
                                .font(.subheadline.weight(.bold).monospacedDigit())
                                .foregroundStyle(DS.textPrimary)
                        }
                    }
                }
                .padding(12)
                .background(DS.surface)
                .clipShape(RoundedRectangle(cornerRadius: 14, style: .continuous))
                .overlay(RoundedRectangle(cornerRadius: 14, style: .continuous).stroke(DS.border, lineWidth: 1))
            }

            VStack(alignment: .leading, spacing: 6) {
                Text(ShowdownLinkCopy15350.yourNameHeading)
                    .font(.subheadline.weight(.bold))
                    .foregroundStyle(DS.textPrimary)
                nameField(identifier: "messagesShowdown15351.inviteName")
            }

            primaryButton(title: ShowdownLinkCopy15350.playTheseTenButton) {
                vm.beginInvitePlay()
            }
            .accessibilityIdentifier("messagesShowdown15351.playInvite")
        }
        .padding(16)
        .background(DS.cardBg)
        .clipShape(RoundedRectangle(cornerRadius: 20, style: .continuous))
        .overlay(RoundedRectangle(cornerRadius: 20, style: .continuous).stroke(DS.border, lineWidth: 1.5))
    }

    private func playingPanel(card: ShowdownLinkPublicCard15350) -> some View {
        let isLastCard = vm.currentIndex == max(0, vm.cards.count - 1)
        let playerName = ShowdownLinkRoundViewModel15350.resolvedNickname(
            vm.typedNickname,
            seatNumber: vm.finishedSeatNames.count + 1
        )
        return VStack(alignment: .leading, spacing: 14) {
            HStack {
                Text("Card \(vm.currentIndex + 1) of \(vm.cards.count)")
                    .font(.caption.weight(.heavy))
                    .foregroundStyle(DS.textSecondaryReadable)
                Spacer(minLength: 8)
                Text("\(card.emoji) \(RodeoTopic14919.label(forServed: card.topic))")
                    .font(.caption.weight(.bold))
                    .foregroundStyle(DS.textPrimary)
                    .padding(.horizontal, 10)
                    .padding(.vertical, 5)
                    .background(DS.surface)
                    .clipShape(RoundedRectangle(cornerRadius: dynamicTypeSize.isAccessibilitySize ? 12 : 999, style: .continuous))
                    .overlay(RoundedRectangle(cornerRadius: dynamicTypeSize.isAccessibilitySize ? 12 : 999, style: .continuous).stroke(DS.border, lineWidth: 1))
            }

            Text(card.prompt)
                .font(.title3.weight(.heavy))
                .foregroundStyle(DS.textPrimary)
                .fixedSize(horizontal: false, vertical: true)

            if !card.sub.isEmpty {
                Text(card.sub)
                    .font(.subheadline)
                    .foregroundStyle(DS.textSecondaryReadable)
                    .fixedSize(horizontal: false, vertical: true)
            }

            Divider().overlay(DS.border)

            HStack(alignment: .firstTextBaseline) {
                Text(playerName)
                    .font(.headline.weight(.bold))
                    .foregroundStyle(DS.textPrimary)
                Spacer(minLength: 12)
                Text("\(vm.currentGuess)%")
                    .font(.title2.weight(.heavy).monospacedDigit())
                    .foregroundStyle(DS.textPrimary)
            }

            PercentSliderStepRow15315(
                value: vm.currentGuess,
                sliderLabel: ShowdownCopy14973.sliderAccessibilityLabel(playerName: playerName),
                sliderIdentifier: "messagesShowdown15351.slider",
                stepDownIdentifier: "messagesShowdown15351.stepDown",
                stepUpIdentifier: "messagesShowdown15351.stepUp"
            ) { next in
                vm.setCurrentGuess(next)
            }

            if isLastCard {
                VStack(alignment: .leading, spacing: 6) {
                    Text(ShowdownLinkCopy15350.yourNameHeading)
                        .font(.subheadline.weight(.bold))
                        .foregroundStyle(DS.textPrimary)
                    nameField(identifier: "messagesShowdown15351.submitName")
                }
            }

            Text(ShowdownLinkCopy15350.linkProgressHint)
                .font(.footnote)
                .foregroundStyle(DS.textSecondaryReadable)
                .fixedSize(horizontal: false, vertical: true)

            if let submissionError = vm.submissionError {
                Text(submissionError)
                    .font(.subheadline.weight(.semibold))
                    .foregroundStyle(Color.red)
                    .fixedSize(horizontal: false, vertical: true)
            }

            let actionTitle = isLastCard
                ? (vm.isSubmitting ? ShowdownLinkCopy15350.submittingGuessesButton : ShowdownLinkCopy15350.submitGuessesButton)
                : ShowdownLinkCopy15350.nextCardButton

            primaryButton(title: actionTitle, disabled: vm.isSubmitting) {
                Task { await vm.advanceOrSubmit() }
            }
            .accessibilityIdentifier("messagesShowdown15351.nextOrSubmit")

            if vm.currentIndex > 0 {
                secondaryButton(title: ShowdownLinkCopy15350.previousCardButton) {
                    vm.goToPreviousCard()
                }
            }
        }
        .padding(16)
        .background(DS.cardBg)
        .clipShape(RoundedRectangle(cornerRadius: 20, style: .continuous))
        .overlay(RoundedRectangle(cornerRadius: 20, style: .continuous).stroke(DS.border, lineWidth: 1.5))
    }

    @ViewBuilder
    private func resultPanel(state: ShowdownLinkRoundState15350) -> some View {
        let evaluation = ShowdownLinkRoundViewModel15350.evaluateStandings(for: state)
        let isWaiting = state.seatCount <= 1
        let phase: ShowdownLinkURL15350.MessagesPhaseCampaign = isWaiting ? .invite : .reply
            let sendButtonTitle = coordinator.needsInsertRetry
                ? "Try again"
                : (isWaiting ? "Send in Messages" : "Send reply in Messages")

        VStack(alignment: .leading, spacing: 12) {
            Text(isWaiting ? ShowdownLinkCopy15350.waitingForFriendTitle : evaluation.headline)
                .font(.title2.weight(.heavy))
                .foregroundStyle(DS.textPrimary)
                .fixedSize(horizontal: false, vertical: true)

            Text(
                isWaiting
                    ? "Send this round to your chat. Friends without the app can also play on the web link."
                    : (evaluation.bestPersonLine ?? ShowdownCopy14973.cardRuleLine)
            )
            .font(.subheadline)
            .foregroundStyle(DS.textSecondaryReadable)
            .fixedSize(horizontal: false, vertical: true)

            if let luckNote = evaluation.pureLuckWonMostCardsNote {
                Text(luckNote)
                    .font(.subheadline.weight(.semibold))
                    .foregroundStyle(DS.textPrimary)
                    .fixedSize(horizontal: false, vertical: true)
            }

            if let feedback = coordinator.composerFeedback {
                Text(feedback)
                    .font(.footnote.weight(.semibold))
                    .foregroundStyle(DS.blueReadable)
                    .fixedSize(horizontal: false, vertical: true)
            }

            primaryButton(title: sendButtonTitle, disabled: coordinator.isInsertingMessage) {
                Task { await coordinator.insertPreparedMessage(for: state) }
            }
            .accessibilityIdentifier("messagesShowdown15351.sendBubble")

            secondaryButton(title: copiedWebLink ? "Web link copied" : "Copy web link") {
                let url = ShowdownLinkURL15350.messagesShareURL(
                    roundCode: state.roundCode,
                    sharePath: state.sharePath,
                    phase: phase
                )
                UIPasteboard.general.string = url.absoluteString
                copiedWebLink = true
            }

            if isWaiting {
                secondaryButton(
                    title: vm.isRefreshing
                        ? ShowdownLinkCopy15350.refreshingResultsButton
                        : ShowdownLinkCopy15350.refreshResultsButton
                ) {
                    Task { await vm.refreshResult() }
                }
            } else {
                secondaryButton(
                    title: vm.isCreatingRematch
                        ? ShowdownLinkCopy15350.startingRematchButton
                        : ShowdownLinkCopy15350.rematchButton,
                    disabled: vm.isCreatingRematch
                ) {
                    Task { await coordinator.prepareRematchFromResult(vm: vm, parentCode: state.roundCode) }
                }
            }

            if let refreshError = vm.refreshError {
                Text(refreshError)
                    .font(.footnote.weight(.semibold))
                    .foregroundStyle(Color.red)
            }
            if let rematchError = vm.rematchError {
                Text(rematchError)
                    .font(.footnote.weight(.semibold))
                    .foregroundStyle(Color.red)
            }
        }
        .padding(16)
        .background(DS.cardBg)
        .clipShape(RoundedRectangle(cornerRadius: 20, style: .continuous))
        .overlay(RoundedRectangle(cornerRadius: 20, style: .continuous).stroke(DS.border, lineWidth: 1.5))
        .accessibilityIdentifier("messagesShowdown15351.resultSummary")

        if !evaluation.rows.isEmpty {
            standingsSection(rows: evaluation.rows, viewerSeat: state.viewerSeat)
        }
        cardsBreakdownSection(state: state, displayNameBySeatNumber: evaluation.displayNameBySeatNumber)
    }

    private func standingsSection(rows: [ShowdownLinkStandingRow15350], viewerSeat: Int?) -> some View {
        VStack(alignment: .leading, spacing: 10) {
            Text(ShowdownLinkCopy15350.standingsHeading.uppercased())
                .font(.caption.weight(.heavy))
                .foregroundStyle(DS.textSecondaryReadable)
                .tracking(0.6)

            ForEach(rows) { row in
                Divider().overlay(DS.border)
                let isViewer = row.seatNumber != nil && row.seatNumber == viewerSeat
                HStack(alignment: .center, spacing: 8) {
                    HStack(spacing: 6) {
                        Text(row.displayName)
                            .font(.subheadline.weight(.heavy))
                            .foregroundStyle(row.isLuck ? DS.textSecondaryReadable : DS.textPrimary)
                        if isViewer {
                            Text(ShowdownLinkCopy15350.youBadge)
                                .font(.caption2.weight(.heavy))
                                .foregroundStyle(DS.cardBg)
                                .padding(.horizontal, 7)
                                .padding(.vertical, 2)
                                .background(DS.blueReadable)
                                .clipShape(RoundedRectangle(cornerRadius: 6, style: .continuous))
                        }
                    }
                    Spacer(minLength: 8)
                    VStack(alignment: .trailing, spacing: 2) {
                        Text("\(row.cardsWon) cards")
                            .font(.subheadline.weight(.bold).monospacedDigit())
                            .foregroundStyle(DS.textPrimary)
                        Text(ShowdownLinkCopy15350.totalMissSubtitle(row.totalMiss))
                            .font(.caption2.monospacedDigit())
                            .foregroundStyle(DS.textSecondaryReadable)
                    }
                }
            }
        }
        .padding(16)
        .background(DS.cardBg)
        .clipShape(RoundedRectangle(cornerRadius: 20, style: .continuous))
        .overlay(RoundedRectangle(cornerRadius: 20, style: .continuous).stroke(DS.border, lineWidth: 1.5))
    }

    private func cardsBreakdownSection(
        state: ShowdownLinkRoundState15350,
        displayNameBySeatNumber: [Int: String]
    ) -> some View {
        VStack(alignment: .leading, spacing: 12) {
            Text(ShowdownLinkCopy15350.answersAndDrawsHeading.uppercased())
                .font(.caption.weight(.heavy))
                .foregroundStyle(DS.textSecondaryReadable)
                .tracking(0.6)

            ForEach(Array(state.cards.enumerated()), id: \.offset) { idx, card in
                Divider().overlay(DS.border)
                VStack(alignment: .leading, spacing: 6) {
                    Text("\(idx + 1). \(card.prompt)")
                        .font(.subheadline.weight(.bold))
                        .foregroundStyle(DS.textPrimary)
                        .fixedSize(horizontal: false, vertical: true)

                    if let answer = card.answer {
                        Text("\(answer)% world number")
                            .font(.subheadline.weight(.heavy).monospacedDigit())
                            .foregroundStyle(DS.blueReadable)
                    }

                    ForEach(state.seats) { seat in
                        if let guesses = seat.guesses, idx < guesses.count {
                            let guess = guesses[idx]
                            let label = displayNameBySeatNumber[seat.seatNumber] ?? seat.nickname
                            let missText = card.answer.map { " (off by \(abs($0 - guess)))" } ?? ""
                            Text("\(label): \(guess)%\(missText)")
                                .font(.footnote.monospacedDigit())
                                .foregroundStyle(DS.textPrimary)
                        }
                    }

                    if let luckGuesses = state.luckGuesses, idx < luckGuesses.count {
                        let luck = luckGuesses[idx]
                        let missText = card.answer.map { " (off by \(abs($0 - luck)))" } ?? ""
                        Text("\(ShowdownRules14919.pureLuck): \(luck)%\(missText)")
                            .font(.footnote.monospacedDigit())
                            .foregroundStyle(DS.textSecondaryReadable)
                    }
                }
            }
        }
        .padding(16)
        .background(DS.cardBg)
        .clipShape(RoundedRectangle(cornerRadius: 20, style: .continuous))
        .overlay(RoundedRectangle(cornerRadius: 20, style: .continuous).stroke(DS.border, lineWidth: 1.5))
    }

    private func nameField(identifier: String) -> some View {
        TextField(
            ShowdownLinkCopy15350.yourNamePlaceholder,
            text: Binding(
                get: { vm.typedNickname },
                set: { vm.updateNickname($0) }
            )
        )
        .font(.body.weight(.semibold))
        .foregroundStyle(DS.textPrimary)
        .autocorrectionDisabled(true)
        .textInputAutocapitalization(.words)
        .padding(.horizontal, 12)
        .padding(.vertical, 12)
        .background(DS.surface)
        .clipShape(RoundedRectangle(cornerRadius: 12, style: .continuous))
        .overlay(RoundedRectangle(cornerRadius: 12, style: .continuous).stroke(DS.border, lineWidth: 1))
        .accessibilityIdentifier(identifier)
    }

    private func primaryButton(title: String, disabled: Bool = false, action: @escaping () -> Void) -> some View {
        Button(action: action) {
            Text(title)
                .font(.headline.weight(.bold))
                .foregroundStyle(.white)
                .frame(maxWidth: .infinity)
                .padding(.vertical, 13)
                .background(disabled ? DS.textMuted : DS.blueReadable)
                .clipShape(RoundedRectangle(cornerRadius: 14, style: .continuous))
        }
        .buttonStyle(.plain)
        .disabled(disabled)
    }

    private func secondaryButton(title: String, disabled: Bool = false, action: @escaping () -> Void) -> some View {
        Button(action: action) {
            Text(title)
                .font(.subheadline.weight(.bold))
                .foregroundStyle(DS.textPrimary)
                .frame(maxWidth: .infinity)
                .padding(.vertical, 12)
                .background(DS.surface)
                .clipShape(RoundedRectangle(cornerRadius: 14, style: .continuous))
                .overlay(RoundedRectangle(cornerRadius: 14, style: .continuous).stroke(DS.border, lineWidth: 1.5))
        }
        .buttonStyle(.plain)
        .disabled(disabled)
    }
}
