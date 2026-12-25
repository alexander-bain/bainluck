import SwiftUI

/// Native Oddly Fun Showdown screen (`#14973`, `#14919`), matching Builder C's
/// Drawings 4 & 5 and `frontend/app/guess/showdown/page.tsx`.
struct ShowdownView14973: View {
    @StateObject private var vm: ShowdownViewModel14973
    @StateObject private var cardRatingController: DailyGameCardRatingController15018
    @StateObject private var sharePlayVM: ShowdownSharePlayViewModel15250
    @ObservedObject private var sharePlayCoordinator: ShowdownSharePlayCoordinator15250
    @State private var confirmQuitRound = false
    @Environment(\.dismiss) private var dismiss
    @Environment(\.dynamicTypeSize) private var dynamicTypeSize

    private let ratingDay: String
    private let onBack: (() -> Void)?
    private let sharePlayEnabled: Bool
    private let isEligibleForSharePlayOverride: Bool?

    init(
        viewModel: ShowdownViewModel14973? = nil,
        cardRatingController: DailyGameCardRatingController15018? = nil,
        ratingDay: String? = nil,
        sharePlayViewModel: ShowdownSharePlayViewModel15250? = nil,
        sharePlayCoordinator: ShowdownSharePlayCoordinator15250 = .shared,
        sharePlayEnabled: Bool = ShowdownSharePlayFeature15250.isEnabled,
        isEligibleForSharePlay: Bool? = nil,
        onBack: (() -> Void)? = nil
    ) {
        _vm = StateObject(wrappedValue: viewModel ?? ShowdownViewModel14973())
        _cardRatingController = StateObject(
            wrappedValue: cardRatingController ?? DailyGameCardRatingController15018()
        )
        self.ratingDay = ratingDay ?? DailyGameBadge625A.pacificDayString()
        _sharePlayVM = StateObject(wrappedValue: sharePlayViewModel ?? ShowdownSharePlayViewModel15250())
        self.sharePlayCoordinator = sharePlayCoordinator
        self.sharePlayEnabled = sharePlayEnabled
        self.isEligibleForSharePlayOverride = isEligibleForSharePlay
        self.onBack = onBack
    }

    private var showsSharePlayEntryCard: Bool {
        sharePlayEnabled && (isEligibleForSharePlayOverride ?? sharePlayCoordinator.isEligibleForGroupSession)
    }

    private var isSharePlaySessionViewActive: Bool {
        sharePlayEnabled && (sharePlayCoordinator.hasActiveSession || sharePlayVM.phase != .lobby)
    }

    private func leaveSharePlayIfActive() {
        guard isSharePlaySessionViewActive else { return }
        if sharePlayVM.usesTransport(sharePlayCoordinator) {
            let playerID = sharePlayVM.localPlayerID
            sharePlayVM.leaveGame(notifyTransport: false)
            sharePlayCoordinator.leaveSession(sending: .playerLeft(playerID: playerID))
        } else {
            sharePlayVM.leaveGame()
            sharePlayCoordinator.leaveSession()
        }
    }

    var body: some View {
        Group {
            if let linkVM = vm.activeLinkRoundVM, !isSharePlaySessionViewActive {
                ShowdownLinkRoundView15350(
                    viewModel: linkVM,
                    ratingDay: ratingDay,
                    onStartNewRound: { vm.closeLinkRound() }
                )
            } else {
                ScrollViewReader { proxy in
            ScrollView {
                VStack(alignment: .leading, spacing: 16) {
                    Color.clear
                        .frame(height: 0)
                        .id("showdownTopAnchor")

                    headerSection

                    if isSharePlaySessionViewActive {
                        ShowdownSharePlayGameView15250(
                            vm: sharePlayVM,
                            errorMessage: sharePlayCoordinator.lastErrorMessage,
                            notifyTransportOnLeave: false
                        ) {
                            leaveSharePlayIfActive()
                        }
                    } else {
                        switch vm.phase {
                        case .loading:
                            loadingPanel
                        case .failed(let message):
                            errorPanel(message: message)
                        case .setup:
                            setupPanel
                        case .guess, .reveal:
                            if let card = vm.currentCard {
                                inPlaySection(card: card)
                            }
                        case .final:
                            finalSection
                        }
                    }

                    if vm.numbersReadLine != nil {
                        privacyFooter
                    }
                    backLinkButton
                }
                .padding(.horizontal, 16)
                .padding(.vertical, 14)
                .frame(maxWidth: 520, alignment: .leading)
                .frame(maxWidth: .infinity)
            }
            .onChange(of: vm.phase) { _, newPhase in
                if newPhase != .guess && newPhase != .reveal {
                    confirmQuitRound = false
                }
                proxy.scrollTo("showdownTopAnchor", anchor: .top)
            }
            .confirmationDialog(
                ShowdownCopy14973.quitConfirmTitle,
                isPresented: $confirmQuitRound,
                titleVisibility: .visible
            ) {
                Button(ShowdownCopy14973.quitConfirmAction, role: .destructive) {
                    vm.quitRound()
                }
                .accessibilityIdentifier("showdown14973.confirmQuit")
                Button(ShowdownCopy14973.quitCancelAction, role: .cancel) {}
                    .accessibilityIdentifier("showdown14973.cancelQuit")
            } message: {
                Text(ShowdownCopy14973.quitConfirmMessage)
            }
            .onChange(of: vm.currentIndex) { _, _ in
                proxy.scrollTo("showdownTopAnchor", anchor: .top)
            }
        }
        .background(DS.surface.ignoresSafeArea())
        .navigationTitle(ShowdownCopy14973.navigationTitle)
        #if os(iOS)
        .navigationBarTitleDisplayMode(.inline)
        #endif
        .onAppear {
            AnalyticsService.trackScreen(name: "showdown", type: "guess_showdown")
            vm.refreshSavedLinkRounds()
        }
        .task {
            await vm.loadIfNeeded()
            if sharePlayEnabled {
                if sharePlayVM.bank.isEmpty && !vm.bank.isEmpty {
                    sharePlayVM.updateBank(vm.bank)
                }
                if !sharePlayVM.hasTransport {
                    sharePlayVM.attachTransport(sharePlayCoordinator)
                }
                sharePlayCoordinator.onSessionJoined = { [weak sharePlayVM] participantID in
                    guard let sharePlayVM else { return }
                    sharePlayVM.adoptSessionParticipantID(participantID)
                    if sharePlayVM.phase == .lobby {
                        sharePlayVM.joinLobby()
                    }
                }
                sharePlayCoordinator.onParticipantLeft = { [weak sharePlayVM] leftID in
                    sharePlayVM?.receive(.playerLeft(playerID: leftID))
                }
                sharePlayCoordinator.onSessionEnded = { [weak sharePlayVM] in
                    sharePlayVM?.resetToLobby()
                }
                if let activeParticipantID = sharePlayCoordinator.localParticipantID {
                    sharePlayVM.adoptSessionParticipantID(activeParticipantID)
                    if sharePlayVM.phase == .lobby {
                        sharePlayVM.joinLobby()
                    }
                }
            }
        }
        .onChange(of: vm.bank) { _, bank in
            if sharePlayEnabled, !bank.isEmpty {
                sharePlayVM.updateBank(bank)
            }
        }
        #if os(iOS)
                .sheet(isPresented: Binding(
                    get: { sharePlayEnabled && sharePlayCoordinator.isPresentingSharingSheet(on: .showdown) },
                    set: { sharePlayCoordinator.setPresentingSharingSheet($0, on: .showdown) }
                )) {
                    GroupActivitySharingSheet15250(activity: ShowdownSharePlayActivity15250())
                }
                #endif
            }
        }
        .onDisappear {
            leaveSharePlayIfActive()
        }
    }

    // MARK: - Header

    private var headerSection: some View {
        VStack(spacing: 4) {
            Text(isSharePlaySessionViewActive ? ShowdownSharePlayCopy15250.sharePlayTagline : ShowdownCopy14973.tagline(cardCount: vm.activeRoundCardCount))
                .font(.subheadline)
                .foregroundStyle(DS.textSecondaryReadable)
                .multilineTextAlignment(.center)
                .fixedSize(horizontal: false, vertical: true)

            Text(ShowdownCopy14973.quizNote)
                .font(.subheadline.weight(.bold))
                .foregroundStyle(DS.textPrimary)
                .multilineTextAlignment(.center)
                .fixedSize(horizontal: false, vertical: true)
        }
        .frame(maxWidth: .infinity)
        .padding(.top, 2)
    }

    // MARK: - Loading & Error

    private var loadingPanel: some View {
        VStack(spacing: 12) {
            ProgressView()
                .tint(DS.blueReadable)
            Text(ShowdownCopy14973.loadingMessage)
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
        .accessibilityIdentifier("showdown14973.loading")
    }

    private func errorPanel(message: String) -> some View {
        VStack(alignment: .leading, spacing: 14) {
            Text(message)
                .font(.body.weight(.semibold))
                .foregroundStyle(DS.textPrimary)
                .fixedSize(horizontal: false, vertical: true)

            primaryActionButton(title: ShowdownCopy14973.retryButton) {
                Task {
                    await vm.loadBank()
                }
            }
            .accessibilityIdentifier("showdown14973.retry")
        }
        .padding(16)
        .background(DS.cardBg)
        .clipShape(RoundedRectangle(cornerRadius: 20, style: .continuous))
        .overlay(
            RoundedRectangle(cornerRadius: 20, style: .continuous)
                .stroke(DS.border, lineWidth: 1.5)
        )
        .accessibilityIdentifier("showdown14973.error")
    }

    // MARK: - Setup

    private var setupPanel: some View {
        VStack(alignment: .leading, spacing: 14) {
            Text(ShowdownCopy14973.cardRuleLine(cardCount: vm.selectedCardCount))
                .font(.subheadline.weight(.bold))
                .foregroundStyle(DS.textPrimary)
                .fixedSize(horizontal: false, vertical: true)
                .accessibilityIdentifier("showdown14973.ruleLine")

            VStack(alignment: .leading, spacing: 6) {
                bulletRow(ShowdownCopy14973.setupBulletAllCards(count: vm.selectedCardCount))
                bulletRow(ShowdownCopy14973.setupBulletPureLuckRandom)
                bulletRow(ShowdownCopy14973.setupBulletPace)
            }

            Text(ShowdownCopy14973.whoIsPlayingHeading)
                .font(.headline)
                .foregroundStyle(DS.textPrimary)
                .fixedSize(horizontal: false, vertical: true)

            VStack(spacing: 10) {
                ForEach(vm.typedNames.indices, id: \.self) { idx in
                    TextField(
                        ShowdownCopy14973.playerPlaceholder(seatIndex: idx),
                        text: Binding(
                            get: { vm.typedNames.indices.contains(idx) ? vm.typedNames[idx] : "" },
                            set: { vm.updateTypedName(at: idx, value: $0) }
                        )
                    )
                    .font(.body.weight(.semibold))
                    .foregroundStyle(DS.textPrimary)
                    .autocorrectionDisabled(true)
                    #if os(iOS)
                    .textInputAutocapitalization(.words)
                    #endif
                    .padding(.horizontal, 12)
                    .padding(.vertical, 12)
                    .background(DS.cardBg)
                    .clipShape(RoundedRectangle(cornerRadius: 14, style: .continuous))
                    .overlay(
                        RoundedRectangle(cornerRadius: 14, style: .continuous)
                            .stroke(DS.border, lineWidth: 1.5)
                    )
                    .accessibilityLabel(ShowdownCopy14973.playerFieldAccessibilityLabel(seatIndex: idx))
                    .accessibilityIdentifier("showdown14973.name.\(idx)")
                }
            }

            Group {
                if dynamicTypeSize.isAccessibilitySize {
                    VStack(alignment: .leading, spacing: 10) {
                        if vm.canAddPlayer {
                            secondaryActionButton(title: ShowdownCopy14973.addPlayerButton) {
                                vm.addPlayer()
                            }
                            .accessibilityIdentifier("showdown14973.addPlayer")
                        }
                        if vm.canRemovePlayer {
                            secondaryActionButton(title: ShowdownCopy14973.removeLastPlayerButton) {
                                vm.removeLastPlayer()
                            }
                            .accessibilityIdentifier("showdown14973.removePlayer")
                        }
                    }
                } else {
                    HStack(spacing: 10) {
                        if vm.canAddPlayer {
                            secondaryActionButton(title: ShowdownCopy14973.addPlayerButton) {
                                vm.addPlayer()
                            }
                            .accessibilityIdentifier("showdown14973.addPlayer")
                        }
                        if vm.canRemovePlayer {
                            secondaryActionButton(title: ShowdownCopy14973.removeLastPlayerButton) {
                                vm.removeLastPlayer()
                            }
                            .accessibilityIdentifier("showdown14973.removePlayer")
                        }
                    }
                }
            }

            if !vm.availableCardCounts.isEmpty {
                cardCountSelector
            }

            if showsSharePlayEntryCard {
                ShowdownSharePlayEntryCard15250(
                    errorMessage: sharePlayCoordinator.lastErrorMessage
                ) {
                    Task { await sharePlayCoordinator.startSharePlay(from: .showdown) }
                }
            }

            primaryActionButton(title: ShowdownCopy14973.dealCardsButton(count: vm.selectedCardCount)) {
                vm.startRound()
            }
            .accessibilityIdentifier("showdown14973.start")

            secondaryActionButton(
                title: vm.isStartingLinkRound
                    ? ShowdownLinkCopy15350.startingLinkRoundButton
                    : ShowdownLinkCopy15350.playAndSendLinkButton
            ) {
                Task { await vm.startLinkRound() }
            }
            .frame(maxWidth: .infinity)
            .disabled(vm.isStartingLinkRound)
            .accessibilityIdentifier("showdown14973.playByLink")

            Text(ShowdownLinkCopy15350.playByLinkDescription)
                .font(.footnote)
                .foregroundStyle(DS.textSecondaryReadable)
                .fixedSize(horizontal: false, vertical: true)

            if let notice = vm.linkFallbackNotice {
                Text(notice)
                    .font(.footnote.weight(.semibold))
                    .foregroundStyle(DS.textPrimary)
                    .fixedSize(horizontal: false, vertical: true)
                    .accessibilityIdentifier("showdown14973.setupLinkFallbackNotice")
            }

            if !vm.savedLinkRounds.isEmpty {
                VStack(alignment: .leading, spacing: 8) {
                    Text(ShowdownLinkCopy15350.recentLinkRoundsHeading.uppercased())
                        .font(.caption.weight(.heavy))
                        .foregroundStyle(DS.textSecondaryReadable)
                        .tracking(0.5)

                    ForEach(vm.savedLinkRounds.prefix(5)) { saved in
                        Button {
                            vm.openSavedLinkRound(roundCode: saved.roundCode)
                        } label: {
                            HStack(spacing: 8) {
                                VStack(alignment: .leading, spacing: 2) {
                                    Text(saved.nickname.isEmpty ? ShowdownLinkCopy15350.yourNamePlaceholder : saved.nickname)
                                        .font(.subheadline.weight(.bold))
                                        .foregroundStyle(DS.textPrimary)
                                    Text(ShowdownLinkCopy15350.savedRoundStatusTag(saved))
                                        .font(.caption)
                                        .foregroundStyle(DS.textSecondaryReadable)
                                }
                                Spacer(minLength: 8)
                                Image(systemName: "chevron.right")
                                    .font(.caption.weight(.bold))
                                    .foregroundStyle(DS.textSecondaryReadable)
                            }
                            .padding(10)
                            .frame(maxWidth: .infinity, alignment: .leading)
                            .background(DS.surface)
                            .clipShape(RoundedRectangle(cornerRadius: 12, style: .continuous))
                            .overlay(RoundedRectangle(cornerRadius: 12, style: .continuous).stroke(DS.border, lineWidth: 1))
                        }
                        .buttonStyle(.plain)
                        .accessibilityIdentifier("showdown14973.savedLink.\(saved.roundCode)")
                    }
                }
                .padding(.top, 4)
            }
        }
        .padding(16)
        .background(DS.cardBg)
        .clipShape(RoundedRectangle(cornerRadius: 20, style: .continuous))
        .overlay(
            RoundedRectangle(cornerRadius: 20, style: .continuous)
                .stroke(DS.border, lineWidth: 1.5)
        )
        .accessibilityIdentifier("showdown14973.setup")
    }

    private var cardCountSelector: some View {
        VStack(alignment: .leading, spacing: 8) {
            Text(ShowdownCopy14973.howManyCardsHeading)
                .font(.headline)
                .foregroundStyle(DS.textPrimary)
                .fixedSize(horizontal: false, vertical: true)
                .accessibilityIdentifier("showdown14973.cardCountHeading")

            if dynamicTypeSize.isAccessibilitySize {
                VStack(alignment: .leading, spacing: 8) {
                    ForEach(vm.availableCardCounts, id: \.self) { count in
                        cardCountOptionButton(count)
                    }
                }
            } else {
                HStack(spacing: 8) {
                    ForEach(vm.availableCardCounts, id: \.self) { count in
                        cardCountOptionButton(count)
                    }
                }
            }
        }
        .accessibilityIdentifier("showdown14973.cardCountSelector")
    }

    private func cardCountOptionButton(_ count: Int) -> some View {
        let isSelected = vm.selectedCardCount == count
        return Button {
            vm.selectCardCount(count)
        } label: {
            Text(ShowdownCopy14973.cardCountOptionLabel(count))
                .font(.subheadline.weight(.bold))
                .foregroundStyle(isSelected ? DS.cardBg : DS.textPrimary)
                .frame(maxWidth: .infinity)
                .padding(.vertical, 10)
                .padding(.horizontal, 12)
                .background(isSelected ? DS.textPrimary : DS.cardBg)
                .clipShape(RoundedRectangle(cornerRadius: 12, style: .continuous))
                .overlay(
                    RoundedRectangle(cornerRadius: 12, style: .continuous)
                        .stroke(isSelected ? DS.textPrimary : DS.border, lineWidth: 1.5)
                )
        }
        .buttonStyle(.plain)
        .accessibilityIdentifier("showdown14973.cardCountOption.\(count)")
        .accessibilityAddTraits(isSelected ? .isSelected : [])
    }

    private func bulletRow(_ text: String) -> some View {
        HStack(alignment: .top, spacing: 8) {
            Text("•")
                .font(.subheadline.weight(.bold))
                .foregroundStyle(DS.textPrimary)
            Text(text)
                .font(.subheadline)
                .foregroundStyle(DS.textPrimary)
                .fixedSize(horizontal: false, vertical: true)
        }
    }

    // MARK: - Guess & Reveal

    @ViewBuilder
    private func inPlaySection(card: RodeoCard14919) -> some View {
        if let notice = vm.linkFallbackNotice {
            Text(notice)
                .font(.footnote.weight(.semibold))
                .foregroundStyle(DS.textSecondaryReadable)
                .fixedSize(horizontal: false, vertical: true)
                .frame(maxWidth: .infinity, alignment: .leading)
                .accessibilityIdentifier("showdown14973.linkFallbackNotice")
        }

        Text(ShowdownCopy14973.cardProgressLabel(current: vm.currentIndex + 1, total: vm.activeRoundCardCount))
            .font(.headline.weight(.bold))
            .foregroundStyle(DS.textPrimary)
            .frame(maxWidth: .infinity)
            .multilineTextAlignment(.center)
            .accessibilityIdentifier("showdown14973.cardCount")

        VStack(alignment: .leading, spacing: 12) {
            Text(card.topic.rawValue)
                .font(.caption.weight(.bold))
                .foregroundStyle(DS.textPrimary)
                .fixedSize(horizontal: false, vertical: true)
                .padding(.horizontal, 12)
                .padding(.vertical, 5)
                .background(DS.surface)
                .clipShape(RoundedRectangle(cornerRadius: dynamicTypeSize.isAccessibilitySize ? 12 : 999, style: .continuous))
                .overlay(
                    RoundedRectangle(cornerRadius: dynamicTypeSize.isAccessibilitySize ? 12 : 999, style: .continuous)
                        .stroke(DS.border, lineWidth: 1)
                )

            Text(card.prompt)
                .font(.title2.weight(.heavy))
                .foregroundStyle(DS.textPrimary)
                .fixedSize(horizontal: false, vertical: true)
                .accessibilityIdentifier("showdown14973.cardPrompt")

            if !card.sub.isEmpty {
                Text(card.sub)
                    .font(.subheadline)
                    .foregroundStyle(DS.textSecondaryReadable)
                    .fixedSize(horizontal: false, vertical: true)
                    .accessibilityIdentifier("showdown14973.cardSub")
            }

            if vm.phase == .guess {
                Text(ShowdownCopy14973.guessPrompt)
                    .font(.subheadline.weight(.bold))
                    .foregroundStyle(DS.textPrimary)
                    .fixedSize(horizontal: false, vertical: true)

                ForEach(Array(vm.seats.enumerated()), id: \.offset) { idx, seat in
                    Divider()
                        .overlay(DS.border)
                    if seat.isLuck {
                        HStack(alignment: .center, spacing: 12) {
                            Text(seat.name)
                                .font(.headline.weight(.bold))
                                .foregroundStyle(DS.textSecondaryReadable)
                                .fixedSize(horizontal: false, vertical: true)
                            Spacer(minLength: 12)
                            PureLuckFaceView716A(pose: .picking, size: 40)
                                .accessibilityIdentifier("showdown14973.luckGuess")
                        }
                    } else {
                        VStack(alignment: .leading, spacing: 6) {
                            HStack(alignment: .firstTextBaseline) {
                                Text(seat.name)
                                    .font(.headline.weight(.bold))
                                    .foregroundStyle(DS.textPrimary)
                                    .fixedSize(horizontal: false, vertical: true)
                                Spacer(minLength: 12)
                                Text("\(vm.guessValue(forSeat: idx))%")
                                    .font(.title2.weight(.heavy).monospacedDigit())
                                    .foregroundStyle(DS.textPrimary)
                                    .accessibilityIdentifier("showdown14973.guessValue.\(idx)")
                            }

                            PercentSliderStepRow15315(
                                value: vm.guessValue(forSeat: idx),
                                sliderLabel: ShowdownCopy14973.sliderAccessibilityLabel(playerName: seat.name),
                                sliderIdentifier: "showdown14973.slider.\(idx)",
                                stepDownIdentifier: "showdown14973.stepDown.\(idx)",
                                stepUpIdentifier: "showdown14973.stepUp.\(idx)"
                            ) { next in
                                vm.setGuess(next, forSeat: idx)
                            }
                        }
                    }
                }

                primaryActionButton(title: ShowdownCopy14973.showWorldNumberButton) {
                    vm.revealCurrentCard()
                }
                .accessibilityIdentifier("showdown14973.showWorldNumber")
            } else {
                VStack(spacing: 6) {
                    Text("\(card.answer)%")
                        .font(.system(size: 52, weight: .heavy, design: .rounded).monospacedDigit())
                        .foregroundStyle(DS.textPrimary)
                        .frame(maxWidth: .infinity)
                        .accessibilityIdentifier("showdown14973.answer")

                    Text(ShowdownCopy14973.worldGivesLabel)
                        .font(.subheadline.weight(.bold))
                        .foregroundStyle(DS.textPrimary)
                        .multilineTextAlignment(.center)
                }
                .padding(.vertical, 6)

                let nextTitle = vm.currentIndex + 1 < vm.activeRoundCardCount
                    ? ShowdownCopy14973.nextCardButton
                    : ShowdownCopy14973.seeWhoWonButton
                primaryActionButton(title: nextTitle) {
                    vm.advanceAfterReveal()
                }
                .accessibilityIdentifier("showdown14973.nextCard")

                if card.isServedCardId {
                    DailyGameCardRatingBar15018(
                        controller: cardRatingController,
                        day: ratingDay,
                        cardId: card.id
                    )
                }
            }
        }
        .padding(16)
        .background(DS.cardBg)
        .clipShape(RoundedRectangle(cornerRadius: 20, style: .continuous))
        .overlay(
            RoundedRectangle(cornerRadius: 20, style: .continuous)
                .stroke(DS.border, lineWidth: 1.5)
        )
        .accessibilityIdentifier("showdown14973.card")

        if vm.showBoardInPlay {
            let title = vm.phase == .reveal
                ? ShowdownCopy14973.standingsAfterRevealTitle(cardNumber: vm.currentIndex + 1)
                : ShowdownCopy14973.standingsDuringGuessTitle(completedCount: vm.currentIndex)
            standingsBoard(title: title, said: vm.saidGuessesBySeat, cardsRemain: vm.cardsRemainForBoard)
        }

        Text(ShowdownCopy14973.playingFooter(humanCount: vm.humanPlayerCount))
            .font(.subheadline)
            .foregroundStyle(DS.textSecondaryReadable)
            .frame(maxWidth: .infinity)
            .multilineTextAlignment(.center)
            .fixedSize(horizontal: false, vertical: true)

        secondaryActionButton(title: ShowdownCopy14973.quitGameButton) {
            confirmQuitRound = true
        }
        .frame(maxWidth: .infinity)
        .accessibilityIdentifier("showdown14973.quit")
    }

    // MARK: - Final

    @ViewBuilder
    private var finalSection: some View {
        VStack(alignment: .leading, spacing: 14) {
            HStack(alignment: .center, spacing: 10) {
                if vm.seats.contains(where: \.isLuck) {
                    PureLuckFaceView716A(pose: vm.finalPureLuckPose, size: 48)
                        .accessibilityIdentifier("showdown14973.finalLuckFace")
                }
                Text(ShowdownCopy14973.finalHeadline(winners: vm.cardWinners, totalCards: vm.activeRoundCardCount))
                    .font(.title2.weight(.heavy))
                    .foregroundStyle(DS.textPrimary)
                    .fixedSize(horizontal: false, vertical: true)
                    .accessibilityIdentifier("showdown14973.finalHeadline")
            }

            Text(ShowdownCopy14973.cardRuleLine(cardCount: vm.activeRoundCardCount))
                .font(.subheadline)
                .foregroundStyle(DS.textPrimary)
                .fixedSize(horizontal: false, vertical: true)
                .accessibilityIdentifier("showdown14973.finalRuleLine")

            if let tiebreakNote = ShowdownCopy14973.finalTiebreakNote(standings: vm.cardStandings, winners: vm.cardWinners) {
                Text(tiebreakNote)
                    .font(.subheadline.weight(.semibold))
                    .foregroundStyle(DS.textPrimary)
                    .fixedSize(horizontal: false, vertical: true)
                    .accessibilityIdentifier("showdown14973.finalTiebreakNote")
            }

            if let sharedNote = ShowdownCopy14973.sharedCardNote(standings: vm.cardStandings, totalCards: vm.activeRoundCardCount) {
                Text(sharedNote)
                    .font(.subheadline.weight(.semibold))
                    .foregroundStyle(DS.textPrimary)
                    .fixedSize(horizontal: false, vertical: true)
                    .accessibilityIdentifier("showdown14973.sharedCardNote")
            }

            if vm.pureLuckTookMostCards {
                VStack(alignment: .leading, spacing: 6) {
                    Text(ShowdownCopy14973.pureLuckTookMostCardsNote(winners: vm.cardWinners))
                        .font(.subheadline.weight(.bold))
                        .foregroundStyle(DS.textPrimary)
                        .fixedSize(horizontal: false, vertical: true)
                        .accessibilityIdentifier("showdown14973.luckWonNote")

                    Text(ShowdownCopy14973.pureLuckGuessesLine(vm.luckGuesses, totalCards: vm.activeRoundCardCount))
                        .font(.footnote.monospacedDigit())
                        .foregroundStyle(DS.textSecondaryReadable)
                        .fixedSize(horizontal: false, vertical: true)
                        .accessibilityIdentifier("showdown14973.luckGuesses")

                    if let bestPerson = ShowdownCopy14973.bestPersonLine(bestHumans: vm.bestHumanStandings) {
                        Text(bestPerson)
                            .font(.subheadline.weight(.bold))
                            .foregroundStyle(DS.textPrimary)
                            .fixedSize(horizontal: false, vertical: true)
                            .accessibilityIdentifier("showdown14973.bestPerson")
                    }
                }
                .padding(12)
                .frame(maxWidth: .infinity, alignment: .leading)
                .background(DS.surface)
                .clipShape(RoundedRectangle(cornerRadius: 14, style: .continuous))
                .overlay(
                    RoundedRectangle(cornerRadius: 14, style: .continuous)
                        .stroke(DS.border, lineWidth: 1)
                )
            }

            let playAgainTitle = vm.hasEnoughUnseenAfterRound
                ? ShowdownCopy14973.playAgainNewCardsButton(count: vm.selectedCardCount)
                : ShowdownCopy14973.playAgainMoreCardsButton(count: vm.selectedCardCount)
            primaryActionButton(title: playAgainTitle) {
                vm.startRound()
            }
            .accessibilityIdentifier("showdown14973.playAgain")

            secondaryActionButton(title: ShowdownCopy14973.changePlayersButton) {
                vm.returnToSetup()
            }
            .frame(maxWidth: .infinity)
            .accessibilityIdentifier("showdown14973.changePlayers")
        }
        .padding(16)
        .background(DS.cardBg)
        .clipShape(RoundedRectangle(cornerRadius: 20, style: .continuous))
        .overlay(
            RoundedRectangle(cornerRadius: 20, style: .continuous)
                .stroke(DS.border, lineWidth: 1.5)
        )
        .accessibilityIdentifier("showdown14973.final")

        standingsBoard(title: ShowdownCopy14973.standingsFinalTitle, said: nil, cardsRemain: false)

        if let endChartModel = vm.endChartModel {
            ShowdownWinChanceChart15315(model: endChartModel)
        }
    }

    // MARK: - Standings Board

    func standingsBoard(title: String, said: [Int]?, cardsRemain: Bool) -> some View {
        ShowdownStandingsBoardView14973(
            title: title,
            rows: vm.cardStandings,
            said: said,
            cardsRemain: cardsRemain,
            showSecond: vm.showSecondChanceColumn,
            pureLuckPose: vm.standingsPureLuckPose,
            displayedChance: { vm.displayedChance(forSeat: $0) },
            chanceDelta: { vm.chanceDelta(forSeat: $0) },
            displayedSecondChance: { vm.displayedSecondChance(forSeat: $0) },
            secondChanceDelta: { vm.secondChanceDelta(forSeat: $0) }
        )
    }

    // MARK: - Shared Controls & Footer

    private func primaryActionButton(title: String, action: @escaping () -> Void) -> some View {
        Button(action: action) {
            Text(title)
                .font(.headline.weight(.bold))
                .foregroundStyle(DS.cardBg)
                .frame(maxWidth: .infinity)
                .padding(.vertical, 14)
                .padding(.horizontal, 16)
                .background(DS.textPrimary)
                .clipShape(RoundedRectangle(cornerRadius: 16, style: .continuous))
        }
        .buttonStyle(.plain)
    }

    private func secondaryActionButton(title: String, action: @escaping () -> Void) -> some View {
        Button(action: action) {
            Text(title)
                .font(.subheadline.weight(.bold))
                .foregroundStyle(DS.textPrimary)
                .padding(.vertical, 11)
                .padding(.horizontal, 14)
                .background(DS.cardBg)
                .clipShape(RoundedRectangle(cornerRadius: 14, style: .continuous))
                .overlay(
                    RoundedRectangle(cornerRadius: 14, style: .continuous)
                        .stroke(DS.border, lineWidth: 1.5)
                )
        }
        .buttonStyle(.plain)
    }

    @ViewBuilder
    private var privacyFooter: some View {
        VStack(alignment: .leading, spacing: 6) {
            if let numbersReadLine = vm.numbersReadLine {
                Text(numbersReadLine)
                    .font(.footnote)
                    .foregroundStyle(DS.textSecondaryReadable)
                    .frame(maxWidth: .infinity, alignment: .leading)
                    .fixedSize(horizontal: false, vertical: true)
                    .accessibilityIdentifier("showdown14973.numbersRead")
            }

            if isSharePlaySessionViewActive {
                Text(ShowdownSharePlayCopy15250.lobbyPrivacyNote)
                    .font(.footnote)
                    .foregroundStyle(DS.textSecondaryReadable)
                    .frame(maxWidth: .infinity, alignment: .leading)
                    .fixedSize(horizontal: false, vertical: true)
                    .accessibilityIdentifier("showdown14973.sharePlayPrivacyNote")
            }
        }
    }

    private var backLinkButton: some View {
        Button {
            leaveSharePlayIfActive()
            if let onBack {
                onBack()
            } else {
                dismiss()
            }
        } label: {
            Text(ShowdownCopy14973.backToOddlyFunButton)
                .font(.subheadline.weight(.bold))
                .foregroundStyle(DS.textPrimary)
                .underline()
        }
        .buttonStyle(.plain)
        .frame(maxWidth: .infinity)
        .padding(.bottom, 12)
        .accessibilityIdentifier("showdown14973.back")
    }
}

/// Standings board rendered below Showdown cards and on the final winner screen (#14973, #15315).
/// Reads `@Environment(\.dynamicTypeSize)` inside `body` so accessibility text sizes
/// cleanly stack each player's stats instead of squeezing table columns.
struct ShowdownStandingsBoardView14973: View {
    let title: String
    let rows: [ShowdownRules14919.CardStanding]
    let said: [Int]?
    let cardsRemain: Bool
    let showSecond: Bool
    var pureLuckPose: PureLuckPose716A = .idle
    let displayedChance: (Int) -> Int?
    let chanceDelta: (Int) -> Int?
    let displayedSecondChance: (Int) -> Int?
    let secondChanceDelta: (Int) -> Int?

    @Environment(\.dynamicTypeSize) private var dynamicTypeSize

    var body: some View {
        VStack(alignment: .leading, spacing: 10) {
            Text(title.uppercased())
                .font(.caption.weight(.heavy))
                .foregroundStyle(DS.textSecondaryReadable)
                .tracking(0.6)
                .fixedSize(horizontal: false, vertical: true)

            if dynamicTypeSize.isAccessibilitySize {
                VStack(alignment: .leading, spacing: 10) {
                    ForEach(rows, id: \.seat) { row in
                        Divider()
                            .overlay(DS.border)
                        accessibilityStandingRow(row: row)
                    }
                }
            } else {
                compactStandingsTable
            }

            Text(ShowdownCopy14973.standingsMissRule)
                .font(.caption)
                .foregroundStyle(DS.textSecondaryReadable)
                .fixedSize(horizontal: false, vertical: true)
                .accessibilityIdentifier("showdown14973.missRule")
        }
        .padding(16)
        .background(DS.cardBg)
        .clipShape(RoundedRectangle(cornerRadius: 20, style: .continuous))
        .overlay(
            RoundedRectangle(cornerRadius: 20, style: .continuous)
                .stroke(DS.border, lineWidth: 1.5)
        )
        .accessibilityElement(children: .contain)
        .accessibilityIdentifier("showdown14973.board")
    }

    private var hasPlayedCards: Bool {
        rows.contains { $0.last != nil }
    }

    private var compactStandingsTable: some View {
        VStack(alignment: .leading, spacing: 8) {
            HStack(alignment: .bottom, spacing: 4) {
                Text(ShowdownCopy14973.columnPlayer)
                    .frame(maxWidth: .infinity, alignment: .leading)
                if said != nil {
                    Text(ShowdownCopy14973.columnCard)
                        .frame(width: 52, alignment: .trailing)
                }
                Text(ShowdownCopy14973.columnCards)
                    .frame(width: 54, alignment: .trailing)
                if cardsRemain {
                    Text(showSecond ? ShowdownCopy14973.columnChance1st : ShowdownCopy14973.columnChanceToWin)
                        .frame(width: showSecond ? 58 : 74, alignment: .trailing)
                }
                if showSecond {
                    Text(ShowdownCopy14973.columnChance2nd)
                        .frame(width: 58, alignment: .trailing)
                        .accessibilityIdentifier("showdown14973.secondHeader")
                }
            }
            .font(.caption2.weight(.heavy))
            .foregroundStyle(DS.textSecondaryReadable)
            .multilineTextAlignment(.trailing)

            ForEach(rows, id: \.seat) { row in
                Divider()
                    .overlay(DS.border)
                HStack(alignment: .top, spacing: 4) {
                    HStack(alignment: .center, spacing: 6) {
                        if row.isLuck {
                            PureLuckFaceView716A(pose: pureLuckPose, size: 22)
                        }
                        Text(row.name)
                            .font(.subheadline.weight(.heavy))
                            .foregroundStyle(row.isLuck ? DS.textSecondaryReadable : DS.textPrimary)
                            .fixedSize(horizontal: false, vertical: true)
                    }
                    .frame(maxWidth: .infinity, alignment: .leading)

                    if let said, row.seat < said.count, let miss = row.last {
                        VStack(alignment: .trailing, spacing: 2) {
                            Text("\(said[row.seat])%")
                                .font(.subheadline.weight(.semibold).monospacedDigit())
                                .foregroundStyle(DS.textPrimary)
                            Text(ShowdownCopy14973.offByLabel(miss))
                                .font(.caption2.monospacedDigit())
                                .foregroundStyle(DS.textSecondaryReadable)
                                .lineLimit(1)
                                .fixedSize(horizontal: true, vertical: false)
                        }
                        .frame(width: 52, alignment: .trailing)
                    }

                    VStack(alignment: .trailing, spacing: 2) {
                        Text(ShowdownCopy14973.cardsWonLabel(row.cardsWon))
                            .font(.subheadline.weight(.bold).monospacedDigit())
                            .foregroundStyle(DS.textPrimary)
                            .lineLimit(1)
                            .fixedSize(horizontal: true, vertical: false)
                        if hasPlayedCards {
                            Text(ShowdownCopy14973.totalMissSubline(row.totalMiss))
                                .font(.caption2.monospacedDigit())
                                .foregroundStyle(DS.textSecondaryReadable)
                                .lineLimit(1)
                                .fixedSize(horizontal: true, vertical: false)
                        }
                    }
                    .frame(width: 54, alignment: .trailing)

                    if cardsRemain, let shown = displayedChance(row.seat) {
                        chanceCell(shown: shown, delta: chanceDelta(row.seat), width: showSecond ? 58 : 74)
                    }

                    if showSecond, let shownSecond = displayedSecondChance(row.seat) {
                        chanceCell(shown: shownSecond, delta: secondChanceDelta(row.seat), width: 58)
                    }
                }
            }
        }
    }

    private func chanceCell(shown: Int, delta: Int?, width: CGFloat) -> some View {
        HStack(alignment: .firstTextBaseline, spacing: 2) {
            Text("\(shown)%")
                .font(.subheadline.weight(.semibold).monospacedDigit())
                .foregroundStyle(DS.textPrimary)
            if let delta {
                Text(ShowdownCopy14973.chanceDeltaLabel(delta))
                    .font(.caption2.monospacedDigit())
                    .foregroundStyle(DS.textPrimary)
            }
        }
        .lineLimit(1)
        .fixedSize(horizontal: true, vertical: false)
        .frame(width: width, alignment: .trailing)
    }

    private func accessibilityStandingRow(row: ShowdownRules14919.CardStanding) -> some View {
        VStack(alignment: .leading, spacing: 4) {
            HStack(alignment: .center, spacing: 6) {
                if row.isLuck {
                    PureLuckFaceView716A(pose: pureLuckPose, size: 24)
                }
                Text(row.name)
                    .font(.headline.weight(.heavy))
                    .foregroundStyle(row.isLuck ? DS.textSecondaryReadable : DS.textPrimary)
                    .fixedSize(horizontal: false, vertical: true)
            }

            if let said, row.seat < said.count, let miss = row.last {
                Text("\(said[row.seat])% (\(ShowdownCopy14973.offByLabel(miss)))")
                    .font(.subheadline.monospacedDigit())
                    .foregroundStyle(DS.textPrimary)
                    .fixedSize(horizontal: false, vertical: true)
            }

            let cardsLabel = ShowdownCopy14973.cardsWonLabel(row.cardsWon)
            let cardsText = hasPlayedCards
                ? "Cards: \(cardsLabel) (\(ShowdownCopy14973.totalMissSubline(row.totalMiss)))"
                : "Cards: \(cardsLabel)"
            Text(cardsText)
                .font(.subheadline.weight(.semibold).monospacedDigit())
                .foregroundStyle(DS.textPrimary)
                .fixedSize(horizontal: false, vertical: true)

            if cardsRemain, let shown = displayedChance(row.seat) {
                accessibilityChanceBlock(
                    label: showSecond ? "Chance 1st" : "Chance to win",
                    shown: shown,
                    delta: chanceDelta(row.seat)
                )
            }

            if showSecond, let shownSecond = displayedSecondChance(row.seat) {
                accessibilityChanceBlock(
                    label: "Chance 2nd",
                    shown: shownSecond,
                    delta: secondChanceDelta(row.seat)
                )
            }
        }
        .frame(maxWidth: .infinity, alignment: .leading)
    }

    private func accessibilityChanceBlock(label: String, shown: Int, delta: Int?) -> some View {
        let base = Text("\(label): \(shown)%")
            .font(.subheadline.weight(.semibold).monospacedDigit())
            .foregroundStyle(DS.textPrimary)
        let combined: Text
        if let delta {
            combined = base + Text(" \(ShowdownCopy14973.chanceDeltaLabel(delta))")
                .font(.caption.monospacedDigit())
                .foregroundStyle(DS.textPrimary)
        } else {
            combined = base
        }
        return combined
            .fixedSize(horizontal: false, vertical: true)
    }
}
