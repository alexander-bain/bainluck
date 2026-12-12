import Combine
import Foundation
import Messages
import SwiftUI
#if DEBUG && canImport(Bain_Luck) && !BAINLUCK_MESSAGES_EXTENSION
@testable import Bain_Luck
#endif

/// Coordinates the iMessage extension lifecycle on top of shared `ShowdownLinkRoundViewModel15350` (#15351).
@MainActor
final class MessagesShowdownCoordinator15351: ObservableObject {
    @Published private(set) var isExtensionEnabled: Bool
    @Published private(set) var presentationStyle: MSMessagesAppPresentationStyle = .compact
    @Published private(set) var recentRounds: [ShowdownLinkSavedRound15350] = []
    @Published private(set) var isCreatingRound = false
    @Published private(set) var createErrorMessage: String?
    @Published private(set) var activeRoundViewModel: ShowdownLinkRoundViewModel15350?
    @Published private(set) var composerFeedback: String?
    @Published private(set) var isRematchSession = false

    private let service: any ShowdownLinkRoundServiceProtocol15350
    private let store: ShowdownLinkStore15350
    private let killSwitch: MessagesShowdownKillSwitch15351
    private let defaults: UserDefaults
    private var incomingMessageSession: MSSession?
    private var incomingRoundCode: String?
    private var activeCreateKey: String = UUID().uuidString
    private var recordedCompletionKeys: Set<String> = []

    var onRequestPresentationStyle: ((MSMessagesAppPresentationStyle) -> Void)?
    var onInsertToConversation: ((MessagesShowdownBubbleBuilder15351.PreparedInsert) -> Bool)?

    init(
        service: (any ShowdownLinkRoundServiceProtocol15350)? = nil,
        store: ShowdownLinkStore15350 = ShowdownLinkStore15350.messagesShared(),
        killSwitch: MessagesShowdownKillSwitch15351 = MessagesShowdownKillSwitch15351(),
        defaults: UserDefaults = ShowdownLinkStore15350.messagesSharedDefaults()
    ) {
        self.service = service ?? ShowdownMessagesAPIClient15351.shared
        self.store = store
        self.killSwitch = killSwitch
        self.defaults = defaults
        self.isExtensionEnabled = killSwitch.cachedEnabled()
        self.recentRounds = store.allRounds()
    }

    func refreshKillSwitchAndHistory() async {
        let enabled = await killSwitch.refresh()
        isExtensionEnabled = enabled
        recentRounds = store.allRounds()
    }

    func handleBecomeActive(
        selectedMessage: MSMessage?,
        presentationStyle: MSMessagesAppPresentationStyle
    ) {
        self.presentationStyle = presentationStyle
        self.incomingMessageSession = selectedMessage?.session
        self.recentRounds = store.allRounds()
        self.composerFeedback = nil

        if let url = selectedMessage?.url,
           let code = ShowdownLinkURL15350.roundCode(from: url) {
            incomingRoundCode = code
            isRematchSession = false
            openRound(roundCode: code, requestExpand: presentationStyle == .compact)
        } else {
            incomingRoundCode = nil
        }

        Task { await refreshKillSwitchAndHistory() }
    }

    func handleSelectMessage(_ message: MSMessage?) {
        composerFeedback = nil
        incomingMessageSession = message?.session
        guard let url = message?.url,
              let code = ShowdownLinkURL15350.roundCode(from: url) else {
            return
        }
        incomingRoundCode = code
        isRematchSession = false
        openRound(roundCode: code, requestExpand: true)
    }

    func handlePresentationTransition(to style: MSMessagesAppPresentationStyle) {
        presentationStyle = style
        recentRounds = store.allRounds()
    }

    func startNewRound(requestExpand: Bool = true) async {
        guard isExtensionEnabled, !isCreatingRound else { return }
        isCreatingRound = true
        createErrorMessage = nil
        composerFeedback = nil
        if requestExpand {
            onRequestPresentationStyle?(.expanded)
        }
        defer { isCreatingRound = false }

        do {
            let created = try await service.createShowdownLinkRound15350(createKey: activeCreateKey)
            MessagesShowdownTelemetryBridge15351.record(.started, phase: .invite, defaults: defaults)
            let createdVM = ShowdownLinkRoundViewModel15350(
                preloadedCreation: created,
                initialCreateKey: activeCreateKey,
                service: service,
                store: store
            )
            activeCreateKey = UUID().uuidString
            incomingMessageSession = nil
            incomingRoundCode = nil
            isRematchSession = false
            activeRoundViewModel = createdVM
            recentRounds = store.allRounds()
        } catch let linkError as ShowdownLinkError15350 {
            createErrorMessage = linkError.errorDescription ?? ShowdownLinkCopy15350.unavailableMessage
        } catch {
            createErrorMessage = ShowdownLinkCopy15350.networkErrorMessage
        }
    }

    func openRound(roundCode: String, requestExpand: Bool = true) {
        guard isExtensionEnabled, ShowdownLinkURL15350.isValidRoundCode(roundCode) else { return }
        createErrorMessage = nil
        composerFeedback = nil
        let vm = ShowdownLinkRoundViewModel15350(
            roundCode: roundCode,
            service: service,
            store: store
        )
        activeRoundViewModel = vm
        if requestExpand {
            onRequestPresentationStyle?(.expanded)
        }
        Task { await vm.loadIfNeeded() }
    }

    func backToLauncher(requestCompact: Bool = false) {
        composerFeedback = nil
        createErrorMessage = nil
        activeRoundViewModel = nil
        recentRounds = store.allRounds()
        if requestCompact {
            onRequestPresentationStyle?(.compact)
        }
    }

    func recordSubmissionIfNeeded(for state: ShowdownLinkRoundState15350) {
        let key = "\(state.roundCode)|\(state.seatCount)"
        guard !recordedCompletionKeys.contains(key) else { return }
        recordedCompletionKeys.insert(key)
        recentRounds = store.allRounds()
        if state.seatCount <= 1 {
            MessagesShowdownTelemetryBridge15351.record(.completed, phase: .invite, defaults: defaults)
        } else {
            MessagesShowdownTelemetryBridge15351.record(.replySubmitted, phase: .reply, defaults: defaults)
        }
    }

    @discardableResult
    func insertPreparedMessage(for state: ShowdownLinkRoundState15350) -> Bool {
        let senderName: String = {
            if let viewerSeat = state.viewerSeat,
               let ownSeat = state.seats.first(where: { $0.seatNumber == viewerSeat }) {
                return ownSeat.nickname
            }
            if let first = state.seats.first {
                return first.nickname
            }
            return activeRoundViewModel?.typedNickname ?? "Player 1"
        }()

        let existingSession: MSSession? = {
            if let incomingRoundCode,
               incomingRoundCode == state.roundCode,
               !isRematchSession {
                return incomingMessageSession
            }
            return nil
        }()

        guard let prepared = MessagesShowdownBubbleBuilder15351.prepareMessage(
            roundCode: state.roundCode,
            sharePath: state.sharePath,
            senderName: senderName,
            seatCount: state.seatCount,
            existingSession: existingSession,
            isRematch: isRematchSession
        ) else {
            composerFeedback = "Could not build the Showdown bubble right now."
            return false
        }

        let inserted = onInsertToConversation?(prepared) ?? false
        if inserted {
            MessagesShowdownTelemetryBridge15351.record(
                .composerInserted,
                phase: prepared.phase,
                defaults: defaults
            )
            MessagesShowdownTelemetryBridge15351.record(
                .share,
                phase: prepared.phase,
                defaults: defaults
            )
            composerFeedback = "Added to your message. Tap Send to deliver."
            onRequestPresentationStyle?(.compact)
        } else {
            composerFeedback = "Open a chat in Messages to send this round."
        }
        return inserted
    }

    func prepareRematchFromResult(vm: ShowdownLinkRoundViewModel15350, parentCode: String) async {
        await vm.startRematch()
        if vm.roundCode != parentCode {
            isRematchSession = true
            incomingMessageSession = nil
            incomingRoundCode = nil
            MessagesShowdownTelemetryBridge15351.record(.started, phase: .invite, defaults: defaults)
        }
        recentRounds = store.allRounds()
    }
}
