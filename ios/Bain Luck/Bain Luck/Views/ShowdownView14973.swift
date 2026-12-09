import SwiftUI

/// Native Oddly Fun Showdown screen (`#14973`, `#14919`), matching Builder C's
/// Drawings 4 & 5 and `frontend/app/guess/showdown/page.tsx`.
struct ShowdownView14973: View {
    @StateObject private var vm: ShowdownViewModel14973
    @StateObject private var sharePlayVM: ShowdownSharePlayViewModel15250
    @ObservedObject private var sharePlayCoordinator: ShowdownSharePlayCoordinator15250
    @Environment(\.dismiss) private var dismiss
    @Environment(\.dynamicTypeSize) private var dynamicTypeSize

    private let onBack: (() -> Void)?
    private let sharePlayEnabled: Bool

    init(
        viewModel: ShowdownViewModel14973? = nil,
        sharePlayViewModel: ShowdownSharePlayViewModel15250? = nil,
        sharePlayCoordinator: ShowdownSharePlayCoordinator15250 = .shared,
        sharePlayEnabled: Bool = ShowdownSharePlayFeature15250.isEnabled,
        onBack: (() -> Void)? = nil
    ) {
        _vm = StateObject(wrappedValue: viewModel ?? ShowdownViewModel14973())
        _sharePlayVM = StateObject(wrappedValue: sharePlayViewModel ?? ShowdownSharePlayViewModel15250())
        self.sharePlayCoordinator = sharePlayCoordinator
        self.sharePlayEnabled = sharePlayEnabled
        self.onBack = onBack
    }

    private var isSharePlaySessionViewActive: Bool {
        sharePlayEnabled && (sharePlayCoordinator.hasActiveSession || sharePlayVM.phase != .lobby)
    }

    var body: some View {
        ScrollViewReader { proxy in
            ScrollView {
                VStack(alignment: .leading, spacing: 16) {
                    Color.clear
                        .frame(height: 0)
                        .id("showdownTopAnchor")

                    headerSection

                    if isSharePlaySessionViewActive {
                        ShowdownSharePlayGameView15250(vm: sharePlayVM) {
                            sharePlayCoordinator.leaveSession()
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

                    privacyFooter
                    backLinkButton
                }
                .padding(.horizontal, 16)
                .padding(.vertical, 14)
                .frame(maxWidth: 520, alignment: .leading)
                .frame(maxWidth: .infinity)
            }
            .onChange(of: vm.phase) { _, _ in
                proxy.scrollTo("showdownTopAnchor", anchor: .top)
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
        }
        .task {
            await vm.loadIfNeeded()
            if sharePlayVM.bank.isEmpty && !vm.bank.isEmpty {
                sharePlayVM.updateBank(vm.bank)
            }
            if sharePlayEnabled {
                if !sharePlayVM.hasTransport {
                    sharePlayVM.attachTransport(sharePlayCoordinator)
                }
                sharePlayCoordinator.onParticipantLeft = { [weak sharePlayVM] leftID in
                    sharePlayVM?.receive(.playerLeft(playerID: leftID))
                }
            }
        }
        .onChange(of: vm.bank) { _, bank in
            if !bank.isEmpty {
                sharePlayVM.updateBank(bank)
            }
        }
        #if os(iOS)
        .sheet(isPresented: Binding(
            get: { sharePlayEnabled && sharePlayCoordinator.showingSharingSheet },
            set: { sharePlayCoordinator.showingSharingSheet = $0 }
        )) {
            GroupActivitySharingSheet15250(activity: ShowdownSharePlayActivity15250())
        }
        #endif
    }

    // MARK: - Header

    private var headerSection: some View {
        VStack(spacing: 4) {
            Text(isSharePlaySessionViewActive ? ShowdownSharePlayCopy15250.sharePlayTagline : ShowdownCopy14973.tagline)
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
            VStack(alignment: .leading, spacing: 6) {
                bulletRow(ShowdownCopy14973.setupBulletGolf)
                bulletRow(ShowdownCopy14973.setupBulletPureLuck(ShowdownRules14919.pureLuckGuess))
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

            if sharePlayEnabled {
                ShowdownSharePlayEntryCard15250 {
                    Task { await sharePlayCoordinator.startSharePlay() }
                }
            }

            primaryActionButton(title: ShowdownCopy14973.dealTenCardsButton) {
                vm.startRound()
            }
            .accessibilityIdentifier("showdown14973.start")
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
        Text(ShowdownCopy14973.cardProgressLabel(current: vm.currentIndex + 1, total: ShowdownRules14919.cardsPerRound))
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

            Text(card.sub)
                .font(.subheadline)
                .foregroundStyle(DS.textSecondaryReadable)
                .fixedSize(horizontal: false, vertical: true)

            if vm.phase == .guess {
                Text(ShowdownCopy14973.guessPrompt)
                    .font(.subheadline.weight(.bold))
                    .foregroundStyle(DS.textPrimary)
                    .fixedSize(horizontal: false, vertical: true)

                ForEach(Array(vm.seats.enumerated()), id: \.offset) { idx, seat in
                    Divider()
                        .overlay(DS.border)
                    if seat.isLuck {
                        HStack(alignment: .firstTextBaseline) {
                            Text(seat.name)
                                .font(.headline.weight(.bold))
                                .foregroundStyle(DS.textSecondaryReadable)
                                .fixedSize(horizontal: false, vertical: true)
                            Spacer(minLength: 12)
                            Text("\(ShowdownRules14919.pureLuckGuess)%")
                                .font(.title2.weight(.heavy).monospacedDigit())
                                .foregroundStyle(DS.textPrimary)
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

                            Slider(
                                value: Binding(
                                    get: { Double(vm.guessValue(forSeat: idx)) },
                                    set: { vm.setGuess(Int($0.rounded()), forSeat: idx) }
                                ),
                                in: 1...99,
                                step: 1
                            )
                            .tint(DS.blueReadable)
                            .accessibilityLabel(ShowdownCopy14973.sliderAccessibilityLabel(playerName: seat.name))
                            .accessibilityIdentifier("showdown14973.slider.\(idx)")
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

                let nextTitle = vm.currentIndex + 1 < ShowdownRules14919.cardsPerRound
                    ? ShowdownCopy14973.nextCardButton
                    : ShowdownCopy14973.seeWhoWonButton
                primaryActionButton(title: nextTitle) {
                    vm.advanceAfterReveal()
                }
                .accessibilityIdentifier("showdown14973.nextCard")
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
    }

    // MARK: - Final

    @ViewBuilder
    private var finalSection: some View {
        VStack(alignment: .leading, spacing: 14) {
            Text(ShowdownCopy14973.winnerHeadline(winners: vm.roundWinners, bestAverage: vm.winningAverageMiss))
                .font(.title2.weight(.heavy))
                .foregroundStyle(DS.textPrimary)
                .fixedSize(horizontal: false, vertical: true)

            Text(ShowdownCopy14973.finalLowestAverageWins)
                .font(.subheadline)
                .foregroundStyle(DS.textPrimary)
                .fixedSize(horizontal: false, vertical: true)

            let playAgainTitle = vm.hasTenUnseenAfterRound
                ? ShowdownCopy14973.playAgainNewCardsButton
                : ShowdownCopy14973.playAgainMoreCardsButton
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
    }

    // MARK: - Standings Board

    func standingsBoard(title: String, said: [Int]?, cardsRemain: Bool) -> some View {
        ShowdownStandingsBoardView14973(
            title: title,
            rows: vm.standingsRows,
            said: said,
            cardsRemain: cardsRemain,
            displayedChance: { vm.displayedChance(forSeat: $0) },
            chanceDelta: { vm.chanceDelta(forSeat: $0) }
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

            Text(isSharePlaySessionViewActive ? ShowdownSharePlayCopy15250.lobbyPrivacyNote : ShowdownCopy14973.localDevicePrivacyNote)
                .font(.footnote)
                .foregroundStyle(DS.textSecondaryReadable)
                .frame(maxWidth: .infinity, alignment: .leading)
                .fixedSize(horizontal: false, vertical: true)
        }
    }

    private var backLinkButton: some View {
        Button {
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

/// Standings board rendered below Showdown cards and on the final winner screen (#14973).
/// Reads `@Environment(\.dynamicTypeSize)` inside `body` so accessibility text sizes
/// cleanly stack each player's stats instead of squeezing four table columns.
struct ShowdownStandingsBoardView14973: View {
    let title: String
    let rows: [ShowdownStanding14919]
    let said: [Int]?
    let cardsRemain: Bool
    let displayedChance: (Int) -> Int?
    let chanceDelta: (Int) -> Int?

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

    private var compactStandingsTable: some View {
        VStack(alignment: .leading, spacing: 8) {
            HStack(alignment: .bottom, spacing: 8) {
                Text(ShowdownCopy14973.columnPlayer)
                    .frame(maxWidth: .infinity, alignment: .leading)
                if said != nil {
                    Text(ShowdownCopy14973.columnThisCard)
                        .frame(width: 78, alignment: .trailing)
                }
                Text(ShowdownCopy14973.columnAverageMiss)
                    .frame(width: 72, alignment: .trailing)
                if cardsRemain {
                    Text(ShowdownCopy14973.columnChanceToWin)
                        .frame(width: 74, alignment: .trailing)
                }
            }
            .font(.caption2.weight(.heavy))
            .foregroundStyle(DS.textSecondaryReadable)
            .multilineTextAlignment(.trailing)

            ForEach(rows, id: \.seat) { row in
                Divider()
                    .overlay(DS.border)
                HStack(alignment: .top, spacing: 8) {
                    Text(row.name)
                        .font(.subheadline.weight(.heavy))
                        .foregroundStyle(row.isLuck ? DS.textSecondaryReadable : DS.textPrimary)
                        .fixedSize(horizontal: false, vertical: true)
                        .frame(maxWidth: .infinity, alignment: .leading)

                    if let said, row.seat < said.count, let miss = row.last {
                        VStack(alignment: .trailing, spacing: 2) {
                            Text("\(said[row.seat])%")
                                .font(.subheadline.weight(.semibold).monospacedDigit())
                                .foregroundStyle(DS.textPrimary)
                            Text(ShowdownCopy14973.offByLabel(miss))
                                .font(.caption.monospacedDigit())
                                .foregroundStyle(DS.textSecondaryReadable)
                                .lineLimit(1)
                                .fixedSize(horizontal: true, vertical: false)
                        }
                        .frame(width: 78, alignment: .trailing)
                    }

                    Text(row.average.map(RodeoRules14919.oneDecimal) ?? ShowdownCopy14973.noAverageYet)
                        .font(.subheadline.weight(.semibold).monospacedDigit())
                        .foregroundStyle(DS.textPrimary)
                        .frame(width: 72, alignment: .trailing)

                    if cardsRemain, let shown = displayedChance(row.seat) {
                        VStack(alignment: .trailing, spacing: 2) {
                            Text("\(shown)%")
                                .font(.subheadline.weight(.semibold).monospacedDigit())
                                .foregroundStyle(DS.textPrimary)
                            if let delta = chanceDelta(row.seat) {
                                Text(ShowdownCopy14973.chanceDeltaLabel(delta))
                                    .font(.caption.weight(.bold).monospacedDigit())
                                    .foregroundStyle(delta > 0 ? DS.greenReadable : DS.danger)
                            }
                        }
                        .frame(width: 74, alignment: .trailing)
                    }
                }
            }
        }
    }

    private func accessibilityStandingRow(row: ShowdownStanding14919) -> some View {
        VStack(alignment: .leading, spacing: 4) {
            Text(row.name)
                .font(.headline.weight(.heavy))
                .foregroundStyle(row.isLuck ? DS.textSecondaryReadable : DS.textPrimary)
                .fixedSize(horizontal: false, vertical: true)

            if let said, row.seat < said.count, let miss = row.last {
                Text("\(said[row.seat])% (\(ShowdownCopy14973.offByLabel(miss)))")
                    .font(.subheadline.monospacedDigit())
                    .foregroundStyle(DS.textPrimary)
                    .fixedSize(horizontal: false, vertical: true)
            }

            let avgLabel = row.average.map(RodeoRules14919.oneDecimal) ?? ShowdownCopy14973.noAverageYet
            Text("Average miss: \(avgLabel)")
                .font(.subheadline.weight(.semibold).monospacedDigit())
                .foregroundStyle(DS.textPrimary)
                .fixedSize(horizontal: false, vertical: true)

            if cardsRemain, let shown = displayedChance(row.seat) {
                VStack(alignment: .leading, spacing: 2) {
                    Text("Chance to win: \(shown)%")
                        .font(.subheadline.weight(.semibold).monospacedDigit())
                        .foregroundStyle(DS.textPrimary)
                        .fixedSize(horizontal: false, vertical: true)
                    if let delta = chanceDelta(row.seat) {
                        Text(ShowdownCopy14973.chanceDeltaLabel(delta))
                            .font(.subheadline.weight(.bold).monospacedDigit())
                            .foregroundStyle(delta > 0 ? DS.greenReadable : DS.danger)
                            .fixedSize(horizontal: false, vertical: true)
                    }
                }
            }
        }
        .frame(maxWidth: .infinity, alignment: .leading)
    }
}
