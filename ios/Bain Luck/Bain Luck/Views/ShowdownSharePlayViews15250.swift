import GroupActivities
import SwiftUI
#if os(iOS)
import UIKit
#endif

/// First-screen and Oddly Fun SharePlay entry block (#15250, Call 253).
/// Draws Apple's SharePlay mark, **"Play on SharePlay"**, and one subtitle line.
struct ShowdownSharePlayEntryCard15250: View {
    var errorMessage: String? = nil
    var includeInviteShareLink: Bool = true
    let onStartSharePlay: () -> Void

    var body: some View {
        VStack(alignment: .leading, spacing: 8) {
            Button(action: onStartSharePlay) {
                HStack(spacing: 10) {
                    Image(systemName: "shareplay")
                        .font(.headline.weight(.bold))
                        .imageScale(.medium)
                    Text(ShowdownSharePlayCopy15250.playOnSharePlayButton)
                        .font(.headline.weight(.bold))
                }
                .foregroundStyle(DS.cardBg)
                .frame(maxWidth: .infinity)
                .padding(.vertical, 14)
                .padding(.horizontal, 16)
                .background(DS.blueReadable)
                .clipShape(RoundedRectangle(cornerRadius: 16, style: .continuous))
            }
            .buttonStyle(.plain)
            .accessibilityIdentifier("showdown15250.playOnSharePlay")

            HStack(alignment: .firstTextBaseline, spacing: 8) {
                Text(ShowdownSharePlayCopy15250.playOnSharePlaySubtitle)
                    .font(.subheadline)
                    .foregroundStyle(DS.textSecondaryReadable)
                    .fixedSize(horizontal: false, vertical: true)
                    .accessibilityIdentifier("showdown15250.sharePlaySubtitle")

                if includeInviteShareLink {
                    Spacer(minLength: 4)
                    ShareLink(
                        item: ShowdownSharePlayActivity15250(),
                        preview: SharePreview(ShowdownCopy14973.navigationTitle)
                    ) {
                        Image(systemName: "square.and.arrow.up")
                            .font(.subheadline.weight(.semibold))
                            .foregroundStyle(DS.blueReadable)
                            .frame(minWidth: 32, minHeight: 32)
                    }
                    .accessibilityLabel(ShowdownSharePlayCopy15250.shareSheetTitle)
                    .accessibilityIdentifier("showdown15250.shareLink")
                    .recordsShareOpened {
                        AnalyticsService.trackShareOpened(
                            contentType: "game",
                            itemId: "showdown_shareplay",
                            method: "native",
                            itemName: ShowdownCopy14973.navigationTitle,
                            sourceSection: "showdown_shareplay"
                        )
                    }
                }
            }

            if let errorMessage, !errorMessage.isEmpty {
                Text(errorMessage)
                    .font(.footnote.weight(.semibold))
                    .foregroundStyle(DS.danger)
                    .fixedSize(horizontal: false, vertical: true)
                    .accessibilityIdentifier("showdown15250.errorMessage")
            }
        }
    }
}

/// Active multi-device SharePlay Showdown session UI (#15250, Call 253).
/// Reuses `ShowdownStandingsBoardView14973` and `ShowdownCopy14973` while keeping
/// local slider movement private until reveal.
struct ShowdownSharePlayGameView15250: View {
    @ObservedObject var vm: ShowdownSharePlayViewModel15250
    var errorMessage: String? = nil
    var notifyTransportOnLeave: Bool = true
    let onLeave: () -> Void

    @Environment(\.dynamicTypeSize) private var dynamicTypeSize

    var body: some View {
        VStack(alignment: .leading, spacing: 16) {
            if let errorMessage, !errorMessage.isEmpty {
                Text(errorMessage)
                    .font(.footnote.weight(.semibold))
                    .foregroundStyle(DS.danger)
                    .fixedSize(horizontal: false, vertical: true)
                    .accessibilityIdentifier("showdown15250.gameErrorMessage")
            }

            switch vm.phase {
            case .lobby:
                lobbySection
            case .guess, .reveal:
                if let card = vm.currentCard {
                    inPlaySection(card: card)
                }
            case .final:
                finalSection
            }
        }
        .onAppear {
            AnalyticsService.trackScreen(name: "showdown_shareplay", type: "guess_showdown")
        }
    }

    // MARK: - Lobby

    private var lobbySection: some View {
        VStack(alignment: .leading, spacing: 14) {
            HStack(spacing: 8) {
                Image(systemName: "shareplay")
                    .font(.subheadline.weight(.bold))
                    .foregroundStyle(DS.blueReadable)
                Text(ShowdownSharePlayCopy15250.playersJoinedCount(vm.lobbyMemberNames.count))
                    .font(.subheadline.weight(.bold))
                    .foregroundStyle(DS.blueReadable)
            }
            .accessibilityIdentifier("showdown15250.lobbyCount")

            Text(ShowdownSharePlayCopy15250.yourNameHeading)
                .font(.headline)
                .foregroundStyle(DS.textPrimary)

            TextField(
                ShowdownSharePlayCopy15250.yourNamePlaceholder,
                text: Binding(
                    get: { vm.localNickname },
                    set: { vm.updateLocalNickname($0) }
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
            .onSubmit {
                vm.joinLobby()
            }
            .accessibilityIdentifier("showdown15250.nicknameField")

            if !vm.lobbyMemberNames.isEmpty {
                VStack(alignment: .leading, spacing: 6) {
                    ForEach(Array(vm.lobbyMemberNames.enumerated()), id: \.offset) { _, name in
                        HStack(spacing: 8) {
                            Circle()
                                .fill(DS.greenReadable)
                                .frame(width: 8, height: 8)
                            Text(name)
                                .font(.subheadline.weight(.semibold))
                                .foregroundStyle(DS.textPrimary)
                        }
                    }
                }
            }

            if vm.isStarter {
                primaryButton(title: ShowdownCopy14973.dealTenCardsButton) {
                    vm.joinLobby()
                    vm.dealRound()
                }
                .accessibilityIdentifier("showdown15250.dealTenCards")
            } else {
                Text(ShowdownSharePlayCopy15250.waitingForStarterDeal)
                    .font(.subheadline.weight(.semibold))
                    .foregroundStyle(DS.textSecondaryReadable)
                    .fixedSize(horizontal: false, vertical: true)
            }

            secondaryButton(title: ShowdownSharePlayCopy15250.leaveButton) {
                vm.leaveGame(notifyTransport: notifyTransportOnLeave)
                onLeave()
            }
            .frame(maxWidth: .infinity)
            .accessibilityIdentifier("showdown15250.leave")
        }
        .padding(16)
        .background(DS.cardBg)
        .clipShape(RoundedRectangle(cornerRadius: 20, style: .continuous))
        .overlay(
            RoundedRectangle(cornerRadius: 20, style: .continuous)
                .stroke(DS.border, lineWidth: 1.5)
        )
        .accessibilityIdentifier("showdown15250.lobby")
    }

    // MARK: - Guess & Reveal

    @ViewBuilder
    private func inPlaySection(card: RodeoCard14919) -> some View {
        Text(ShowdownCopy14973.cardProgressLabel(current: vm.currentIndex + 1, total: ShowdownRules14919.cardsPerRound))
            .font(.headline.weight(.bold))
            .foregroundStyle(DS.textPrimary)
            .frame(maxWidth: .infinity)
            .multilineTextAlignment(.center)
            .accessibilityIdentifier("showdown15250.cardCount")

        VStack(alignment: .leading, spacing: 12) {
            HStack(alignment: .center, spacing: 8) {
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

                Spacer(minLength: 8)

                if vm.phase == .guess {
                    HStack(spacing: 5) {
                        Image(systemName: "shareplay")
                            .font(.caption2.weight(.bold))
                        Text(ShowdownSharePlayCopy15250.lockedInCount(
                            locked: vm.lockedActiveHumanCount,
                            total: vm.activeHumanCount
                        ))
                        .font(.caption.weight(.bold).monospacedDigit())
                    }
                    .foregroundStyle(DS.blueReadable)
                    .padding(.horizontal, 10)
                    .padding(.vertical, 5)
                    .background(DS.blueReadable.opacity(0.12))
                    .clipShape(RoundedRectangle(cornerRadius: 999, style: .continuous))
                    .accessibilityIdentifier("showdown15250.lockedCount")
                }
            }

            Text(card.prompt)
                .font(.title2.weight(.heavy))
                .foregroundStyle(DS.textPrimary)
                .fixedSize(horizontal: false, vertical: true)

            Text(card.sub)
                .font(.subheadline)
                .foregroundStyle(DS.textSecondaryReadable)
                .fixedSize(horizontal: false, vertical: true)

            if vm.phase == .guess {
                Text(ShowdownSharePlayCopy15250.localGuessPrompt)
                    .font(.subheadline.weight(.bold))
                    .foregroundStyle(DS.textPrimary)
                    .fixedSize(horizontal: false, vertical: true)

                Divider()
                    .overlay(DS.border)

                VStack(alignment: .leading, spacing: 6) {
                    HStack(alignment: .firstTextBaseline) {
                        Text(localSeatDisplayName)
                            .font(.headline.weight(.bold))
                            .foregroundStyle(DS.textPrimary)
                            .fixedSize(horizontal: false, vertical: true)
                        Spacer(minLength: 12)
                        Text("\(vm.localGuess)%")
                            .font(.title2.weight(.heavy).monospacedDigit())
                            .foregroundStyle(DS.textPrimary)
                            .accessibilityIdentifier("showdown15250.localGuessValue")
                    }

                    Slider(
                        value: Binding(
                            get: { Double(vm.localGuess) },
                            set: { vm.setLocalGuess(Int($0.rounded())) }
                        ),
                        in: 1...99,
                        step: 1
                    )
                    .tint(DS.blueReadable)
                    .disabled(vm.isLocalLockedIn || !vm.isLocalSeated)
                    .accessibilityLabel(ShowdownCopy14973.sliderAccessibilityLabel(playerName: localSeatDisplayName))
                    .accessibilityIdentifier("showdown15250.localSlider")
                }

                if !vm.isLocalSeated {
                    Text(ShowdownSharePlayCopy15250.joiningSeatStatus)
                        .font(.subheadline.weight(.semibold))
                        .foregroundStyle(DS.textSecondaryReadable)
                        .frame(maxWidth: .infinity, alignment: .center)
                        .fixedSize(horizontal: false, vertical: true)
                        .padding(.vertical, 6)
                        .accessibilityIdentifier("showdown15250.joiningSeat")
                } else if vm.isLocalLockedIn {
                    Text(ShowdownSharePlayCopy15250.waitingForPlayers)
                        .font(.subheadline.weight(.semibold))
                        .foregroundStyle(DS.textSecondaryReadable)
                        .frame(maxWidth: .infinity, alignment: .center)
                        .fixedSize(horizontal: false, vertical: true)
                        .padding(.vertical, 6)
                        .accessibilityIdentifier("showdown15250.waitingLocked")
                } else {
                    primaryButton(title: ShowdownSharePlayCopy15250.lockInButton) {
                        vm.lockIn()
                    }
                    .accessibilityIdentifier("showdown15250.lockIn")
                }

                if vm.isStarter {
                    secondaryButton(title: ShowdownSharePlayCopy15250.revealNowButton) {
                        vm.requestReveal()
                    }
                    .frame(maxWidth: .infinity)
                    .accessibilityIdentifier("showdown15250.showWorldNumber")
                }
            } else {
                VStack(spacing: 6) {
                    Text("\(card.answer)%")
                        .font(.system(size: 52, weight: .heavy, design: .rounded).monospacedDigit())
                        .foregroundStyle(DS.textPrimary)
                        .frame(maxWidth: .infinity)
                        .accessibilityIdentifier("showdown15250.answer")

                    Text(ShowdownCopy14973.worldGivesLabel)
                        .font(.subheadline.weight(.bold))
                        .foregroundStyle(DS.textPrimary)
                        .multilineTextAlignment(.center)
                }
                .padding(.vertical, 6)

                if vm.isStarter {
                    let nextTitle = vm.currentIndex + 1 < ShowdownRules14919.cardsPerRound
                        ? ShowdownCopy14973.nextCardButton
                        : ShowdownCopy14973.seeWhoWonButton
                    primaryButton(title: nextTitle) {
                        vm.advanceAfterReveal()
                    }
                    .accessibilityIdentifier("showdown15250.nextCard")
                } else if vm.hasPendingAdvanceFromStarter {
                    let nextTitle = vm.currentIndex + 1 < ShowdownRules14919.cardsPerRound
                        ? ShowdownCopy14973.nextCardButton
                        : ShowdownCopy14973.seeWhoWonButton
                    primaryButton(title: nextTitle) {
                        vm.consumePendingAdvance()
                    }
                    .accessibilityIdentifier("showdown15250.nextCard")
                } else {
                    Text(ShowdownSharePlayCopy15250.waitingForStarterNext)
                        .font(.subheadline.weight(.semibold))
                        .foregroundStyle(DS.textSecondaryReadable)
                        .frame(maxWidth: .infinity, alignment: .center)
                        .fixedSize(horizontal: false, vertical: true)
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
        .accessibilityIdentifier("showdown15250.card")

        if vm.showBoardInPlay {
            let title = vm.phase == .reveal
                ? ShowdownCopy14973.standingsAfterRevealTitle(cardNumber: vm.currentIndex + 1)
                : ShowdownCopy14973.standingsDuringGuessTitle(completedCount: vm.currentIndex)
            ShowdownStandingsBoardView14973(
                title: title,
                rows: vm.cardStandings,
                said: vm.saidGuessesBySeat,
                cardsRemain: vm.cardsRemainForBoard,
                showSecond: false,
                displayedChance: { vm.displayedChance(forSeat: $0) },
                chanceDelta: { vm.chanceDelta(forSeat: $0) },
                displayedSecondChance: { _ in nil },
                secondChanceDelta: { _ in nil }
            )
        }

        Text(ShowdownCopy14973.playingFooter(humanCount: vm.humanPlayerCount))
            .font(.subheadline)
            .foregroundStyle(DS.textSecondaryReadable)
            .frame(maxWidth: .infinity)
            .multilineTextAlignment(.center)
            .fixedSize(horizontal: false, vertical: true)

        secondaryButton(title: ShowdownSharePlayCopy15250.leaveButton) {
            vm.leaveGame(notifyTransport: notifyTransportOnLeave)
            onLeave()
        }
        .frame(maxWidth: .infinity)
        .accessibilityIdentifier("showdown15250.inPlayLeave")
    }

    // MARK: - Final

    private var finalSection: some View {
        VStack(alignment: .leading, spacing: 16) {
            VStack(alignment: .leading, spacing: 14) {
                Text(ShowdownCopy14973.finalHeadline(winners: vm.cardWinnerStandings))
                    .font(.title2.weight(.heavy))
                    .foregroundStyle(DS.textPrimary)
                    .fixedSize(horizontal: false, vertical: true)
                    .accessibilityIdentifier("showdown15250.finalHeadline")

                Text(ShowdownCopy14973.cardRuleLine)
                    .font(.subheadline)
                    .foregroundStyle(DS.textPrimary)
                    .fixedSize(horizontal: false, vertical: true)
                    .accessibilityIdentifier("showdown15250.finalRuleLine")

                if vm.pureLuckTookMostCards {
                    VStack(alignment: .leading, spacing: 6) {
                        Text(ShowdownCopy14973.pureLuckTookMostCardsNote(winners: vm.cardWinnerStandings))
                            .font(.subheadline.weight(.bold))
                            .foregroundStyle(DS.textPrimary)
                            .fixedSize(horizontal: false, vertical: true)
                            .accessibilityIdentifier("showdown15250.luckWonNote")

                        if !vm.luckGuesses.isEmpty {
                            Text(ShowdownCopy14973.pureLuckGuessesLine(vm.luckGuesses))
                                .font(.footnote.monospacedDigit())
                                .foregroundStyle(DS.textSecondaryReadable)
                                .fixedSize(horizontal: false, vertical: true)
                                .accessibilityIdentifier("showdown15250.luckGuesses")
                        }

                        if let bestPerson = ShowdownCopy14973.bestPersonLine(bestHumans: vm.bestHumanCardStandings) {
                            Text(bestPerson)
                                .font(.subheadline.weight(.bold))
                                .foregroundStyle(DS.textPrimary)
                                .fixedSize(horizontal: false, vertical: true)
                                .accessibilityIdentifier("showdown15250.bestPerson")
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

                primaryButton(title: ShowdownSharePlayCopy15250.leaveButton) {
                    vm.leaveGame(notifyTransport: notifyTransportOnLeave)
                    onLeave()
                }
                .accessibilityIdentifier("showdown15250.finalLeave")
            }
            .padding(16)
            .background(DS.cardBg)
            .clipShape(RoundedRectangle(cornerRadius: 20, style: .continuous))
            .overlay(
                RoundedRectangle(cornerRadius: 20, style: .continuous)
                    .stroke(DS.border, lineWidth: 1.5)
            )
            .accessibilityIdentifier("showdown15250.final")

            ShowdownStandingsBoardView14973(
                title: ShowdownCopy14973.standingsFinalTitle,
                rows: vm.cardStandings,
                said: nil,
                cardsRemain: false,
                showSecond: false,
                displayedChance: { vm.displayedChance(forSeat: $0) },
                chanceDelta: { vm.chanceDelta(forSeat: $0) },
                displayedSecondChance: { _ in nil },
                secondChanceDelta: { _ in nil }
            )
        }
    }

    private var localSeatDisplayName: String {
        if let match = vm.seats.first(where: { $0.id == vm.localPlayerID }) {
            return match.name
        }
        return ShowdownRules14919.seatName(vm.localNickname, seat: 0)
    }

    private func primaryButton(title: String, action: @escaping () -> Void) -> some View {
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

    private func secondaryButton(title: String, action: @escaping () -> Void) -> some View {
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
}

#if os(iOS)
/// Presents Apple's standard SharePlay invitation sheet when starting off a call (#15250).
struct GroupActivitySharingSheet15250: UIViewControllerRepresentable {
    let activity: ShowdownSharePlayActivity15250

    func makeUIViewController(context: Context) -> UIViewController {
        do {
            return try GroupActivitySharingController(activity)
        } catch {
            return UIViewController()
        }
    }

    func updateUIViewController(_ uiViewController: UIViewController, context: Context) {}
}
#endif
