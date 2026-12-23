import SwiftUI

/// Screen for link-shared Showdown rounds (#15350 Step 5, Call 273, 743: A):
/// - Maker play & `"Send to a friend"` share sheet
/// - Friend invite landing (`"Play these ten cards"`)
/// - Returning sender `"Waiting for a friend to play"` status
/// - Shared `743: A` standings, card-by-card breakdown, and `"Rematch"`.
struct ShowdownLinkRoundView15350: View {
    @StateObject private var vm: ShowdownLinkRoundViewModel15350
    @StateObject private var cardRatingController: DailyGameCardRatingController15018
    @Environment(\.dismiss) private var dismiss
    @Environment(\.dynamicTypeSize) private var dynamicTypeSize

    @State private var showShareSheet = false
    private let ratingDay: String
    private let onStartNewRound: (() -> Void)?
    private let onShareOpened: ((String) -> Void)?

    init(
        viewModel: ShowdownLinkRoundViewModel15350? = nil,
        roundCode: String = "",
        preloadedCreation: ShowdownLinkRoundCreateResponse15350? = nil,
        initialNickname: String = "",
        service: any ShowdownLinkRoundServiceProtocol15350 = APIClient.shared,
        cardRatingController: DailyGameCardRatingController15018? = nil,
        ratingDay: String? = nil,
        onStartNewRound: (() -> Void)? = nil,
        onShareOpened: ((String) -> Void)? = nil
    ) {
        let initialVM = viewModel ?? ShowdownLinkRoundViewModel15350(
            roundCode: roundCode,
            preloadedCreation: preloadedCreation,
            initialNickname: initialNickname,
            service: service
        )
        _vm = StateObject(wrappedValue: initialVM)
        _cardRatingController = StateObject(
            wrappedValue: cardRatingController ?? DailyGameCardRatingController15018()
        )
        self.ratingDay = ratingDay ?? DailyGameBadge625A.pacificDayString()
        self.onStartNewRound = onStartNewRound
        self.onShareOpened = onShareOpened
    }

    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 16) {
                headerSection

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
        .background(DS.surface.ignoresSafeArea())
        .navigationTitle(ShowdownLinkCopy15350.navigationTitle)
        #if os(iOS)
        .navigationBarTitleDisplayMode(.inline)
        #endif
        .onAppear {
            AnalyticsService.trackScreen(name: "showdown_link", type: "guess_showdown")
        }
        .task {
            await vm.loadIfNeeded()
        }
        .sheet(isPresented: $showShareSheet) {
            DailyGameShareSheet12619(
                text: ShowdownLinkCopy15350.shareMessage(roundCode: vm.roundCode, sharePath: vm.sharePath)
            )
            .presentationDetents([.medium, .large])
        }
    }

    // MARK: - Header

    private var headerSection: some View {
        VStack(spacing: 4) {
            Text(ShowdownCopy14973.cardRuleLine)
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
    }

    // MARK: - Loading & Error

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
        .accessibilityIdentifier("showdown15350.loading")
    }

    private func errorPanel(message: String) -> some View {
        VStack(alignment: .leading, spacing: 14) {
            Text(message)
                .font(.body.weight(.semibold))
                .foregroundStyle(DS.textPrimary)
                .fixedSize(horizontal: false, vertical: true)

            primaryButton(title: ShowdownLinkCopy15350.tryAgainButton) {
                Task { await vm.loadRound(roundCode: vm.roundCode) }
            }
            .accessibilityIdentifier("showdown15350.retry")

            secondaryButton(title: ShowdownLinkCopy15350.startYourOwnButton) {
                if let onStartNewRound {
                    onStartNewRound()
                } else {
                    dismiss()
                }
            }
            .accessibilityIdentifier("showdown15350.startOwn")
        }
        .padding(16)
        .background(DS.cardBg)
        .clipShape(RoundedRectangle(cornerRadius: 20, style: .continuous))
        .overlay(RoundedRectangle(cornerRadius: 20, style: .continuous).stroke(DS.border, lineWidth: 1.5))
        .accessibilityIdentifier("showdown15350.error")
    }

    // MARK: - Friend Invite Landing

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

            Text(ShowdownCopy14973.setupBulletPureLuckRandom)
                .font(.subheadline)
                .foregroundStyle(DS.textSecondaryReadable)
                .fixedSize(horizontal: false, vertical: true)
                .accessibilityIdentifier("showdown15350.pureLuckSetupNote")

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
                            .fixedSize(horizontal: false, vertical: true)
                    }
                }
                .padding(12)
                .frame(maxWidth: .infinity, alignment: .leading)
                .background(DS.surface)
                .clipShape(RoundedRectangle(cornerRadius: 14, style: .continuous))
                .overlay(RoundedRectangle(cornerRadius: 14, style: .continuous).stroke(DS.border, lineWidth: 1))
                .accessibilityIdentifier("showdown15350.finishedNames")
            }

            if let startingChances = vm.twoPlayerStartingChances {
                VStack(alignment: .leading, spacing: 6) {
                    Text("STARTING CHANCES")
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
                .frame(maxWidth: .infinity, alignment: .leading)
                .background(DS.surface)
                .clipShape(RoundedRectangle(cornerRadius: 14, style: .continuous))
                .overlay(RoundedRectangle(cornerRadius: 14, style: .continuous).stroke(DS.border, lineWidth: 1))
                .accessibilityIdentifier("showdown15350.startingChances")
            }

            Text(ShowdownLinkCopy15350.yourNameHeading)
                .font(.headline)
                .foregroundStyle(DS.textPrimary)

            nameField(identifier: "showdown15350.inviteName")

            primaryButton(title: ShowdownLinkCopy15350.playTheseTenButton) {
                vm.beginInvitePlay()
            }
            .accessibilityIdentifier("showdown15350.playInvite")
        }
        .padding(16)
        .background(DS.cardBg)
        .clipShape(RoundedRectangle(cornerRadius: 20, style: .continuous))
        .overlay(RoundedRectangle(cornerRadius: 20, style: .continuous).stroke(DS.border, lineWidth: 1.5))
        .accessibilityIdentifier("showdown15350.inviteLanding")
    }

    // MARK: - Playing (10 Public Cards, Answers Hidden)

    private func playingPanel(card: ShowdownLinkPublicCard15350) -> some View {
        let total = vm.cards.count
        let isLastCard = vm.currentIndex + 1 >= total
        return VStack(alignment: .leading, spacing: 14) {
            Text(ShowdownCopy14973.cardProgressLabel(current: vm.currentIndex + 1, total: total))
                .font(.headline.weight(.bold))
                .foregroundStyle(DS.textPrimary)
                .frame(maxWidth: .infinity)
                .multilineTextAlignment(.center)
                .accessibilityIdentifier("showdown15350.cardCount")

            VStack(alignment: .leading, spacing: 12) {
                Text(RodeoTopic14919.label(forServed: card.topic))
                    .font(.caption.weight(.bold))
                    .foregroundStyle(DS.textPrimary)
                    .fixedSize(horizontal: false, vertical: true)
                    .padding(.horizontal, 12)
                    .padding(.vertical, 5)
                    .background(DS.surface)
                    .clipShape(RoundedRectangle(cornerRadius: dynamicTypeSize.isAccessibilitySize ? 12 : 999, style: .continuous))
                    .overlay(RoundedRectangle(cornerRadius: dynamicTypeSize.isAccessibilitySize ? 12 : 999, style: .continuous).stroke(DS.border, lineWidth: 1))

                Text(card.prompt)
                    .font(.title2.weight(.heavy))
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
                    Text(ShowdownLinkRoundViewModel15350.resolvedNickname(vm.typedNickname, seatNumber: vm.finishedSeatNames.count + 1))
                        .font(.headline.weight(.bold))
                        .foregroundStyle(DS.textPrimary)
                        .fixedSize(horizontal: false, vertical: true)
                    Spacer(minLength: 12)
                    Text("\(vm.currentGuess)%")
                        .font(.title2.weight(.heavy).monospacedDigit())
                        .foregroundStyle(DS.textPrimary)
                        .accessibilityIdentifier("showdown15350.guessValue")
                }

                PercentSliderStepRow15315(
                    value: vm.currentGuess,
                    sliderLabel: ShowdownCopy14973.sliderAccessibilityLabel(
                        playerName: ShowdownLinkRoundViewModel15350.resolvedNickname(vm.typedNickname, seatNumber: vm.finishedSeatNames.count + 1)
                    ),
                    sliderIdentifier: "showdown15350.slider",
                    stepDownIdentifier: "showdown15350.stepDown",
                    stepUpIdentifier: "showdown15350.stepUp"
                ) { next in
                    vm.setCurrentGuess(next)
                }

                if isLastCard {
                    VStack(alignment: .leading, spacing: 6) {
                        Text(ShowdownLinkCopy15350.yourNameHeading)
                            .font(.subheadline.weight(.bold))
                            .foregroundStyle(DS.textPrimary)
                        nameField(identifier: "showdown15350.submitName")
                    }
                    .padding(.top, 4)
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
                        .accessibilityIdentifier("showdown15350.submitError")
                }

                let actionTitle = isLastCard
                    ? (vm.isSubmitting ? ShowdownLinkCopy15350.submittingGuessesButton : ShowdownLinkCopy15350.submitGuessesButton)
                    : ShowdownLinkCopy15350.nextCardButton

                primaryButton(title: actionTitle, disabled: vm.isSubmitting) {
                    Task { await vm.advanceOrSubmit() }
                }
                .accessibilityIdentifier("showdown15350.nextOrSubmit")

                if vm.currentIndex > 0 {
                    secondaryButton(title: ShowdownLinkCopy15350.previousCardButton) {
                        vm.goToPreviousCard()
                    }
                    .accessibilityIdentifier("showdown15350.previous")
                }
            }
            .padding(16)
            .background(DS.cardBg)
            .clipShape(RoundedRectangle(cornerRadius: 20, style: .continuous))
            .overlay(RoundedRectangle(cornerRadius: 20, style: .continuous).stroke(DS.border, lineWidth: 1.5))
        }
        .accessibilityIdentifier("showdown15350.playing")
    }

    // MARK: - Waiting & Result (`seats.count == 1` vs `>= 2`)

    @ViewBuilder
    private func resultPanel(state: ShowdownLinkRoundState15350) -> some View {
        let evaluation = ShowdownLinkRoundViewModel15350.evaluateStandings(for: state)
        let isWaitingForFriend = state.seats.count <= 1
        let viewerLuckPose: PureLuckPose716A? = {
            guard !isWaitingForFriend,
                  let viewerSeat = state.viewerSeat,
                  let viewerRow = evaluation.rows.first(where: { $0.seatNumber == viewerSeat }),
                  let luckRow = evaluation.rows.first(where: \.isLuck) else {
                return nil
            }
            return PureLuckPose716A.showdownFinalResultPose(
                playerCardsWon: viewerRow.cardsWon,
                playerTotalMiss: viewerRow.totalMiss,
                pureLuckCardsWon: luckRow.cardsWon,
                pureLuckTotalMiss: luckRow.totalMiss
            )
        }()

        VStack(alignment: .leading, spacing: 14) {
            if isWaitingForFriend {
                Text(ShowdownLinkCopy15350.makerLockedTitle)
                    .font(.title2.weight(.heavy))
                    .foregroundStyle(DS.textPrimary)
                    .fixedSize(horizontal: false, vertical: true)
                    .accessibilityIdentifier("showdown15350.makerLockedTitle")

                VStack(alignment: .leading, spacing: 6) {
                    Text(ShowdownLinkCopy15350.waitingForFriendTitle)
                        .font(.headline.weight(.bold))
                        .foregroundStyle(DS.textPrimary)
                        .fixedSize(horizontal: false, vertical: true)
                    Text(ShowdownLinkCopy15350.waitingForFriendBody)
                        .font(.subheadline)
                        .foregroundStyle(DS.textPrimary)
                        .fixedSize(horizontal: false, vertical: true)
                }
                .padding(12)
                .frame(maxWidth: .infinity, alignment: .leading)
                .background(DS.surface)
                .clipShape(RoundedRectangle(cornerRadius: 14, style: .continuous))
                .overlay(RoundedRectangle(cornerRadius: 14, style: .continuous).stroke(DS.border, lineWidth: 1))
                .accessibilityIdentifier("showdown15350.waitingBanner")
            } else {
                HStack(alignment: .center, spacing: 10) {
                    if let viewerLuckPose {
                        PureLuckFaceView716A(pose: viewerLuckPose, size: 48)
                            .accessibilityIdentifier("showdown15350.finalLuckFace")
                    }
                    Text(evaluation.headline)
                        .font(.title2.weight(.heavy))
                        .foregroundStyle(DS.textPrimary)
                        .fixedSize(horizontal: false, vertical: true)
                        .accessibilityIdentifier("showdown15350.winnerHeadline")
                }
            }

            if let luckWonNote = evaluation.pureLuckWonMostCardsNote {
                VStack(alignment: .leading, spacing: 6) {
                    Text(luckWonNote)
                        .font(.subheadline.weight(.bold))
                        .foregroundStyle(DS.textPrimary)
                        .fixedSize(horizontal: false, vertical: true)
                        .accessibilityIdentifier("showdown15350.luckWonNote")
                    if let luckGuesses = state.luckGuesses {
                        Text(ShowdownCopy14973.pureLuckGuessesLine(luckGuesses))
                            .font(.footnote.monospacedDigit())
                            .foregroundStyle(DS.textSecondaryReadable)
                            .fixedSize(horizontal: false, vertical: true)
                    }
                    if let bestPerson = evaluation.bestPersonLine {
                        Text(bestPerson)
                            .font(.subheadline.weight(.bold))
                            .foregroundStyle(DS.textPrimary)
                            .fixedSize(horizontal: false, vertical: true)
                            .accessibilityIdentifier("showdown15350.bestPerson")
                    }
                }
                .padding(12)
                .frame(maxWidth: .infinity, alignment: .leading)
                .background(DS.surface)
                .clipShape(RoundedRectangle(cornerRadius: 14, style: .continuous))
                .overlay(RoundedRectangle(cornerRadius: 14, style: .continuous).stroke(DS.border, lineWidth: 1))
            } else if let luckMiss = evaluation.rows.first(where: \.isLuck)?.totalMiss ?? state.result?.pureLuck.totalMiss {
                Text(ShowdownLinkCopy15350.pureLuckComparisonLine(luckMiss))
                    .font(.subheadline)
                    .foregroundStyle(DS.textPrimary)
                    .fixedSize(horizontal: false, vertical: true)
                    .accessibilityIdentifier("showdown15350.pureLuckNote")
            }

            if isWaitingForFriend {
                primaryButton(title: ShowdownLinkCopy15350.sendToFriendButton) {
                    openShareSheet()
                }
                .accessibilityIdentifier("showdown15350.sendToFriend")

                secondaryButton(title: vm.isRefreshing ? ShowdownLinkCopy15350.refreshingResultsButton : ShowdownLinkCopy15350.refreshResultsButton) {
                    Task { await vm.refreshResult() }
                }
                .accessibilityIdentifier("showdown15350.refresh")
            } else {
                primaryButton(title: vm.isCreatingRematch ? ShowdownLinkCopy15350.startingRematchButton : ShowdownLinkCopy15350.rematchButton) {
                    Task { await vm.startRematch() }
                }
                .accessibilityIdentifier("showdown15350.rematch")

                if state.seatsRemaining > 0 {
                    secondaryButton(title: ShowdownLinkCopy15350.sendToFriendButton) {
                        openShareSheet()
                    }
                    .accessibilityIdentifier("showdown15350.sendToFriend")
                }

                secondaryButton(title: vm.isRefreshing ? ShowdownLinkCopy15350.refreshingResultsButton : ShowdownLinkCopy15350.refreshResultsButton) {
                    Task { await vm.refreshResult() }
                }
                .accessibilityIdentifier("showdown15350.refresh")
            }

            if let refreshError = vm.refreshError {
                Text(refreshError)
                    .font(.footnote.weight(.semibold))
                    .foregroundStyle(Color.red)
                    .fixedSize(horizontal: false, vertical: true)
            }
            if let rematchError = vm.rematchError {
                Text(rematchError)
                    .font(.footnote.weight(.semibold))
                    .foregroundStyle(Color.red)
                    .fixedSize(horizontal: false, vertical: true)
            }
        }
        .padding(16)
        .background(DS.cardBg)
        .clipShape(RoundedRectangle(cornerRadius: 20, style: .continuous))
        .overlay(RoundedRectangle(cornerRadius: 20, style: .continuous).stroke(DS.border, lineWidth: 1.5))
        .accessibilityIdentifier("showdown15350.resultSummary")

        if !evaluation.rows.isEmpty {
            standingsSection(rows: evaluation.rows, viewerSeat: state.viewerSeat, viewerLuckPose: viewerLuckPose)
        }

        cardsBreakdownSection(state: state, displayNameBySeatNumber: evaluation.displayNameBySeatNumber)
    }

    private func standingsSection(
        rows: [ShowdownLinkStandingRow15350],
        viewerSeat: Int?,
        viewerLuckPose: PureLuckPose716A?
    ) -> some View {
        VStack(alignment: .leading, spacing: 10) {
            Text(ShowdownLinkCopy15350.standingsHeading.uppercased())
                .font(.caption.weight(.heavy))
                .foregroundStyle(DS.textSecondaryReadable)
                .tracking(0.6)

            ForEach(rows) { row in
                Divider().overlay(DS.border)
                let isViewer = row.seatNumber != nil && row.seatNumber == viewerSeat
                if dynamicTypeSize.isAccessibilitySize {
                    VStack(alignment: .leading, spacing: 4) {
                        seatTitleRow(row: row, isViewer: isViewer, viewerLuckPose: viewerLuckPose)
                        Text("\(ShowdownCopy14973.cardsWonLabel(row.cardsWon)), \(ShowdownLinkCopy15350.totalMissSubtitle(row.totalMiss))")
                            .font(.subheadline.weight(.semibold).monospacedDigit())
                            .foregroundStyle(DS.textPrimary)
                            .fixedSize(horizontal: false, vertical: true)
                    }
                } else {
                    HStack(alignment: .center, spacing: 8) {
                        seatTitleRow(row: row, isViewer: isViewer, viewerLuckPose: viewerLuckPose)
                        Spacer(minLength: 8)
                        VStack(alignment: .trailing, spacing: 2) {
                            Text(ShowdownCopy14973.cardsWonLabel(row.cardsWon))
                                .font(.subheadline.weight(.bold).monospacedDigit())
                                .foregroundStyle(DS.textPrimary)
                            Text(ShowdownLinkCopy15350.totalMissSubtitle(row.totalMiss))
                                .font(.caption2.monospacedDigit())
                                .foregroundStyle(DS.textSecondaryReadable)
                        }
                    }
                }
            }

            Text(ShowdownCopy14973.standingsMissRule)
                .font(.caption)
                .foregroundStyle(DS.textSecondaryReadable)
                .fixedSize(horizontal: false, vertical: true)
                .accessibilityIdentifier("showdown15350.missRule")
        }
        .padding(16)
        .background(DS.cardBg)
        .clipShape(RoundedRectangle(cornerRadius: 20, style: .continuous))
        .overlay(RoundedRectangle(cornerRadius: 20, style: .continuous).stroke(DS.border, lineWidth: 1.5))
        .accessibilityIdentifier("showdown15350.standings")
    }

    private func seatTitleRow(
        row: ShowdownLinkStandingRow15350,
        isViewer: Bool,
        viewerLuckPose: PureLuckPose716A?
    ) -> some View {
        HStack(spacing: 6) {
            if row.isLuck, let viewerLuckPose {
                PureLuckFaceView716A(pose: viewerLuckPose, size: 22)
            }
            Text(row.displayName)
                .font(.subheadline.weight(.heavy))
                .foregroundStyle(row.isLuck ? DS.textSecondaryReadable : DS.textPrimary)
                .fixedSize(horizontal: false, vertical: true)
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
                                .fixedSize(horizontal: false, vertical: true)
                        }
                    }

                    if let luckGuesses = state.luckGuesses, idx < luckGuesses.count {
                        let luck = luckGuesses[idx]
                        let missText = card.answer.map { " (off by \(abs($0 - luck)))" } ?? ""
                        Text("\(ShowdownRules14919.pureLuck): \(luck)%\(missText)")
                            .font(.footnote.monospacedDigit())
                            .foregroundStyle(DS.textSecondaryReadable)
                            .fixedSize(horizontal: false, vertical: true)
                    }

                    if card.isServedCardId {
                        DailyGameCardRatingBar15018(
                            controller: cardRatingController,
                            day: ratingDay,
                            cardId: card.id
                        )
                    }
                }
            }
        }
        .padding(16)
        .background(DS.cardBg)
        .clipShape(RoundedRectangle(cornerRadius: 20, style: .continuous))
        .overlay(RoundedRectangle(cornerRadius: 20, style: .continuous).stroke(DS.border, lineWidth: 1.5))
        .accessibilityIdentifier("showdown15350.cardsBreakdown")
    }

    // MARK: - Helpers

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
        #if os(iOS)
        .textInputAutocapitalization(.words)
        #endif
        .padding(.horizontal, 12)
        .padding(.vertical, 12)
        .background(DS.cardBg)
        .clipShape(RoundedRectangle(cornerRadius: 14, style: .continuous))
        .overlay(RoundedRectangle(cornerRadius: 14, style: .continuous).stroke(DS.border, lineWidth: 1.5))
        .accessibilityIdentifier(identifier)
    }

    private func openShareSheet() {
        AnalyticsService.trackShareOpened(
            contentType: "game",
            itemId: "showdown",
            method: "native",
            itemName: nil,
            sourceSection: "showdown"
        )
        onShareOpened?(ShowdownLinkCopy15350.shareMessage(roundCode: vm.roundCode, sharePath: vm.sharePath))
        showShareSheet = true
    }

    private func primaryButton(title: String, disabled: Bool = false, action: @escaping () -> Void) -> some View {
        Button(action: action) {
            Text(title)
                .font(.headline.weight(.bold))
                .foregroundStyle(DS.cardBg)
                .frame(maxWidth: .infinity)
                .padding(.vertical, 14)
                .padding(.horizontal, 16)
                .background(disabled ? DS.textSecondaryReadable : DS.textPrimary)
                .clipShape(RoundedRectangle(cornerRadius: 16, style: .continuous))
        }
        .buttonStyle(.plain)
        .disabled(disabled)
    }

    private func secondaryButton(title: String, action: @escaping () -> Void) -> some View {
        Button(action: action) {
            Text(title)
                .font(.subheadline.weight(.bold))
                .foregroundStyle(DS.textPrimary)
                .frame(maxWidth: .infinity)
                .padding(.vertical, 11)
                .padding(.horizontal, 14)
                .background(DS.cardBg)
                .clipShape(RoundedRectangle(cornerRadius: 14, style: .continuous))
                .overlay(RoundedRectangle(cornerRadius: 14, style: .continuous).stroke(DS.border, lineWidth: 1.5))
        }
        .buttonStyle(.plain)
    }
}
