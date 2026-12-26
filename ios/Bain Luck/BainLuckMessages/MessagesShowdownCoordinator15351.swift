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
    struct InsertResult: Equatable, Sendable {
        let bubbleInserted: Bool
        let linkInserted: Bool
        let noConversation: Bool

        init(bubbleInserted: Bool, linkInserted: Bool, noConversation: Bool = false) {
            self.bubbleInserted = bubbleInserted
            self.linkInserted = linkInserted
            self.noConversation = noConversation
        }
    }

    private struct PartialInsertProgress {
        var bubbleInserted: Bool = false
        var linkInserted: Bool = false
    }

    private static let recordedSubmissionsKey = "bl_15351_messages_showdown_recorded_submissions"

    @Published private(set) var isExtensionEnabled: Bool
    @Published private(set) var presentationStyle: MSMessagesAppPresentationStyle = .compact
    @Published private(set) var recentRounds: [ShowdownLinkSavedRound15350] = []
    @Published private(set) var isCreatingRound = false
    @Published private(set) var isInsertingMessage = false
    @Published private(set) var needsInsertRetry = false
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
    private var pendingOpenRoundCode: String?
    private var activeCreateKey: String = UUID().uuidString
    private var selectionGeneration: UInt64 = 0
    private var partialInsertProgress: [String: PartialInsertProgress] = [:]
    private var recordedInsertTelemetryKeys: Set<String> = []
    private var recordedCompletionKeys: Set<String>

    var onRequestPresentationStyle: ((MSMessagesAppPresentationStyle) -> Void)?
    var onInsertToConversation: ((MessagesShowdownBubbleBuilder15351.PreparedInsert, _ insertBubble: Bool, _ insertLink: Bool) async -> InsertResult)?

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
        self.recordedCompletionKeys = Set(defaults.stringArray(forKey: Self.recordedSubmissionsKey) ?? [])
    }

    func refreshKillSwitchAndHistory() async {
        let enabled = await killSwitch.refresh()
        isExtensionEnabled = enabled
        recentRounds = store.allRounds()
        if enabled, let pending = pendingOpenRoundCode {
            pendingOpenRoundCode = nil
            openRound(roundCode: pending, requestExpand: true)
        }
    }

    private func refreshActiveRoundAutomaticNickname() {
        let fresh = ShowdownLinkStore15350.signedInPlayerNickname(defaults: defaults) ?? ""
        activeRoundViewModel?.refreshAutomaticNickname(fresh)
    }

    func handleBecomeActive(
        selectedMessage: MSMessage?,
        presentationStyle: MSMessagesAppPresentationStyle
    ) {
        self.presentationStyle = presentationStyle
        self.incomingMessageSession = selectedMessage?.session
        self.recentRounds = store.allRounds()
        self.composerFeedback = nil
        self.needsInsertRetry = false
        refreshActiveRoundAutomaticNickname()

        if let url = selectedMessage?.url,
           let code = ShowdownLinkURL15350.roundCode(from: url) {
            selectionGeneration &+= 1
            incomingRoundCode = code
            isRematchSession = false
            openRound(roundCode: code, requestExpand: presentationStyle == .compact)
        } else {
            incomingRoundCode = nil
            pendingOpenRoundCode = nil
        }

        Task { await refreshKillSwitchAndHistory() }
    }

    func handleSelectMessage(_ message: MSMessage?) {
        composerFeedback = nil
        needsInsertRetry = false
        incomingMessageSession = message?.session
        guard let url = message?.url,
              let code = ShowdownLinkURL15350.roundCode(from: url) else {
            return
        }
        selectionGeneration &+= 1
        incomingRoundCode = code
        isRematchSession = false
        openRound(roundCode: code, requestExpand: true)
    }

    func handlePresentationTransition(to style: MSMessagesAppPresentationStyle) {
        presentationStyle = style
        recentRounds = store.allRounds()
        refreshActiveRoundAutomaticNickname()
    }

    func startNewRound(requestExpand: Bool = true) async {
        guard isExtensionEnabled, !isCreatingRound else { return }
        pendingOpenRoundCode = nil
        selectionGeneration &+= 1
        let generation = selectionGeneration
        isCreatingRound = true
        createErrorMessage = nil
        composerFeedback = nil
        needsInsertRetry = false
        if requestExpand {
            onRequestPresentationStyle?(.expanded)
        }
        defer { isCreatingRound = false }

        do {
            let created = try await service.createShowdownLinkRound15350(createKey: activeCreateKey)
            guard selectionGeneration == generation else { return }
            MessagesShowdownTelemetryBridge15351.record(.started, phase: .invite, defaults: defaults)
            let createdVM = ShowdownLinkRoundViewModel15350(
                preloadedCreation: created,
                initialNickname: ShowdownLinkStore15350.signedInPlayerNickname(defaults: defaults) ?? "",
                initialCreateKey: activeCreateKey,
                service: service,
                store: store,
                automaticNicknameProvider: { [defaults] in
                    ShowdownLinkStore15350.signedInPlayerNickname(defaults: defaults) ?? ""
                }
            )
            createdVM.onLocalSubmissionSucceeded = { [weak self] state in
                self?.recordSubmissionIfNeeded(for: state)
            }
            activeCreateKey = UUID().uuidString
            incomingMessageSession = nil
            incomingRoundCode = nil
            isRematchSession = false
            activeRoundViewModel = createdVM
            recentRounds = store.allRounds()
        } catch let linkError as ShowdownLinkError15350 {
            guard selectionGeneration == generation else { return }
            createErrorMessage = linkError.errorDescription ?? ShowdownLinkCopy15350.unavailableMessage
        } catch {
            guard selectionGeneration == generation else { return }
            createErrorMessage = ShowdownLinkCopy15350.networkErrorMessage
        }
    }

    func openRound(roundCode: String, requestExpand: Bool = true) {
        guard ShowdownLinkURL15350.isValidRoundCode(roundCode) else { return }
        selectionGeneration &+= 1
        guard isExtensionEnabled else {
            pendingOpenRoundCode = roundCode
            return
        }
        pendingOpenRoundCode = nil
        createErrorMessage = nil
        composerFeedback = nil
        needsInsertRetry = false

        if let existing = activeRoundViewModel, existing.roundCode == roundCode {
            refreshActiveRoundAutomaticNickname()
            if requestExpand {
                onRequestPresentationStyle?(.expanded)
            }
            return
        }

        let vm = ShowdownLinkRoundViewModel15350(
            roundCode: roundCode,
            initialNickname: ShowdownLinkStore15350.signedInPlayerNickname(defaults: defaults) ?? "",
            service: service,
            store: store,
            automaticNicknameProvider: { [defaults] in
                ShowdownLinkStore15350.signedInPlayerNickname(defaults: defaults) ?? ""
            }
        )
        vm.onLocalSubmissionSucceeded = { [weak self] state in
            self?.recordSubmissionIfNeeded(for: state)
        }
        activeRoundViewModel = vm
        if requestExpand {
            onRequestPresentationStyle?(.expanded)
        }
        Task { await vm.loadIfNeeded() }
    }

    func backToLauncher(requestCompact: Bool = false) {
        selectionGeneration &+= 1
        pendingOpenRoundCode = nil
        composerFeedback = nil
        needsInsertRetry = false
        createErrorMessage = nil
        activeRoundViewModel = nil
        recentRounds = store.allRounds()
        if requestCompact {
            onRequestPresentationStyle?(.compact)
        }
    }

    func recordSubmissionIfNeeded(for state: ShowdownLinkRoundState15350) {
        guard let viewerSeat = state.viewerSeat else { return }
        let key = "\(state.roundCode)|seat:\(viewerSeat)"
        guard !recordedCompletionKeys.contains(key) else { return }
        recordedCompletionKeys.insert(key)
        defaults.set(Array(recordedCompletionKeys).sorted(), forKey: Self.recordedSubmissionsKey)
        recentRounds = store.allRounds()
        if viewerSeat <= 1 {
            MessagesShowdownTelemetryBridge15351.record(.completed, phase: .invite, defaults: defaults)
        } else {
            MessagesShowdownTelemetryBridge15351.record(.replySubmitted, phase: .reply, defaults: defaults)
        }
    }

    @discardableResult
    func insertPreparedMessage(for state: ShowdownLinkRoundState15350) async -> Bool {
        guard !isInsertingMessage else { return false }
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

        let insertKey = "\(state.roundCode)|\(prepared.phase.rawValue)|\(state.seatCount)|\(isRematchSession)"
        let prior = partialInsertProgress[insertKey] ?? PartialInsertProgress()
        let needBubble = !prior.bubbleInserted
        let needLink = !prior.linkInserted

        isInsertingMessage = true
        defer { isInsertingMessage = false }

        let result = await onInsertToConversation?(prepared, needBubble, needLink)
            ?? InsertResult(bubbleInserted: false, linkInserted: false, noConversation: true)

        let totalBubble = prior.bubbleInserted || result.bubbleInserted
        let totalLink = prior.linkInserted || result.linkInserted

        if (result.bubbleInserted || result.linkInserted) && !recordedInsertTelemetryKeys.contains(insertKey) {
            recordedInsertTelemetryKeys.insert(insertKey)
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
        }

        if totalBubble || totalLink {
            partialInsertProgress.removeValue(forKey: insertKey)
            needsInsertRetry = false
            composerFeedback = totalBubble
                ? "Added to your message. Tap Send to deliver."
                : "Added a round link to your message. Tap Send to deliver."
            onRequestPresentationStyle?(.compact)
            return true
        }

        needsInsertRetry = true
        composerFeedback = result.noConversation
            ? "Open a chat in Messages to send this round."
            : "Could not add this round to your message. Tap Try again."
        return false
    }

    func prepareRematchFromResult(vm: ShowdownLinkRoundViewModel15350, parentCode: String) async {
        await vm.startRematch()
        if vm.roundCode != parentCode {
            isRematchSession = true
            incomingMessageSession = nil
            incomingRoundCode = nil
            composerFeedback = nil
            needsInsertRetry = false
            MessagesShowdownTelemetryBridge15351.record(.started, phase: .invite, defaults: defaults)
        }
        recentRounds = store.allRounds()
    }
}
