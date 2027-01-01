import Combine
import Foundation
import UserNotifications
import os
#if canImport(UIKit)
import UIKit
#endif

private let logger = Logger(subsystem: "com.bainluck", category: "pins")

/// #13084 — identifies one contextual prompt presentation when a reader pins their first game.
struct GameAlertsPinPromptPresentation13084: Identifiable, Equatable {
    let id = UUID()
    let eventID: Int
}

/// #13084 — injectable dependencies for the contextual game-alerts prompt.
struct GameAlertsPromptConfig13084 {
    let preference: GameAlertsPreference13083?
    let authorizationStatus: (@MainActor () async -> UNAuthorizationStatus)?
    let requestPermission: (@MainActor () async -> UNAuthorizationStatus)?

    static let live = GameAlertsPromptConfig13084(
        preference: nil,
        authorizationStatus: nil,
        requestPermission: nil
    )
}

struct PinActionFeedback: Identifiable, Equatable {
    let id = UUID()
    let message: String
    let systemImage: String
    let isWarning: Bool
    /// A save still in flight. The toast stays up until the outcome replaces it,
    /// so "Saving…" never quietly disappears into nothing (#9495).
    var isPending: Bool = false
    var managementType: String? = nil
    var managementAlertTitle: String = "Manage pins"
}

final class PinManager: ObservableObject {
    @Published var pinnedEventIDs: Set<Int> = []
    @Published var pinnedFuturesIDs: Set<Int> = []
    @Published private(set) var orderedEventIDs: [Int] = []
    @Published private(set) var orderedFuturesIDs: [Int] = []
    @Published var feedback: PinActionFeedback?
    /// Pins whose server save has not answered yet, keyed `type:id`.
    @Published private(set) var savingKeys: Set<String> = []

    @Published private(set) var loadState: PinLoadState = .local
    @Published private(set) var identityGeneration = UUID()
    @Published var managementPresentation: PinManagementRequest?
    @Published var gameAlertsOptInPresentation: GameAlertsPinPromptPresentation13084?
    var pendingGameAlertsPromptTask: Task<Void, Never>?
    private var pendingRemovals: Set<SavedPin> = []
    private var binding = PinAccountBinding(userID: nil, authenticated: false)
    private var usesAccountStorage = false
    private var mutationRevision = 0
    private var mutations: [SavedPin: (revision: Int, pinned: Bool)] = [:]
    private var loadRequest = UUID()

    var savedPins: [SavedPin] {
        let events = pinnedEventIDs.map { SavedPin(type: "event", value: $0) }
        let futures = pinnedFuturesIDs.map { SavedPin(type: "future", value: $0) }
        return Set(events + futures).union(pendingRemovals).sorted {
            $0.type == $1.type ? $0.value < $1.value : $0.type < $1.type
        }
    }

    /// #12640 — ordered pin wire items for the paired Apple Watch (events in pin order,
    /// then markets in pin order). Reconciles direct set assignments used in unit tests.
    var watchPinItems12640: [WatchPinWireItem12640] {
        let events = Self.reconcileOrder(ordered: orderedEventIDs, set: pinnedEventIDs)
            .map { WatchPinWireItem12640(kind: .event, id: $0) }
        let futures = Self.reconcileOrder(ordered: orderedFuturesIDs, set: pinnedFuturesIDs)
            .map { WatchPinWireItem12640(kind: .future, id: $0) }
        return WatchPinsWire12640.sanitize(events + futures)
    }

    private static func dedupPreservingOrder(_ ids: [Int]) -> [Int] {
        var seen = Set<Int>()
        return ids.filter { $0 > 0 && seen.insert($0).inserted }
    }

    private static func reconcileOrder(ordered: [Int], set: Set<Int>) -> [Int] {
        let kept = ordered.filter { set.contains($0) }
        let extras = set.subtracting(kept).filter { $0 > 0 }.sorted()
        return dedupPreservingOrder(kept + extras)
    }

    func presentManagement(type: String? = nil) {
        managementPresentation = PinManagementRequest(focusType: type)
        feedback = nil
    }

    /// Only the message being dismissed may clear; a newer message and an open
    /// management destination are independent of this action.
    func dismissFeedback(id: UUID) {
        guard feedback?.id == id else { return }
        feedback = nil
    }

    /// A remembered identity during restore is still that account, not a guest.
    func bindAccount(_ next: PinAccountBinding) {
        guard !usesAccountStorage || binding != next else { return }
        let previousBinding = binding
        let previousPinnedEventIDs = pinnedEventIDs
        usesAccountStorage = true
        binding = next
        isAuthenticated = next.authenticated
        identityGeneration = UUID()
        loadRequest = UUID()
        mutationRevision += 1
        savingKeys.removeAll()
        pendingRemovals.removeAll()
        mutations.removeAll()
        feedback = nil
        managementPresentation = nil
        pendingGameAlertsPromptTask?.cancel()
        pendingGameAlertsPromptTask = nil
        gameAlertsOptInPresentation = nil
        loadFromDefaults()
        loadState = next.userID == nil ? .local : .loading
        lastServerSyncAt = nil
        inFlightRefreshTask?.cancel()
        inFlightRefreshTask = nil
        inFlightRefreshID = nil
        let unpinnedEventIDs: Set<Int>
        if previousBinding.userID != nil, next.userID != previousBinding.userID {
            unpinnedEventIDs = previousPinnedEventIDs
        } else {
            unpinnedEventIDs = previousPinnedEventIDs.subtracting(pinnedEventIDs)
        }
        notifyUnpinnedEvents(unpinnedEventIDs)
    }

    private func notifyUnpinnedEvents(_ eventIDs: Set<Int>) {
        guard !eventIDs.isEmpty, let onEventUnpinned else { return }
        for eventID in eventIDs.sorted() {
            onEventUnpinned(eventID)
        }
    }

    static let maxPinsPerType = 6
    static let crossDeviceRefreshMinInterval: TimeInterval = 15

    /// Writes one pin change to the server: `pinned` true adds, false removes.
    typealias ServerSync = (_ type: String, _ id: Int, _ pinned: Bool) async throws -> Void

    private var eventsKey: String { storageKey("Events") }
    private var futuresKey: String { storageKey("Futures") }
    private func storageKey(_ suffix: String) -> String {
        guard usesAccountStorage else { return "bainluck_pinned\(suffix)" }
        return "bainluck_pins.\(binding.userID.map { "user.\($0)" } ?? "guest").\(suffix)"
    }
    private let defaults: UserDefaults
    private let serverSync: ServerSync
    private let serverLoad: () async throws -> PinsResponse
    private let gameAlertsConfig: GameAlertsPromptConfig13084
    private let onEventUnpinned: (@MainActor (Int) -> Void)?
    private let now: () -> Date
    private var lastServerSyncAt: Date?
    private var inFlightRefreshTask: Task<Bool, Never>?
    private var inFlightRefreshID: UUID?

    /// Whether the user is authenticated (set externally).
    private(set) var isAuthenticated = false

    /// #10874 — the account these pins belong to, so a reader of `savedPins`
    /// (the Spotlight index) can refuse a previous account's set mid-switch.
    var boundUserID: String? { binding.userID }

    convenience init(
        defaults: UserDefaults = .standard,
        allowLegacyGuestPins: Bool = true,
        initialBinding: PinAccountBinding? = nil,
        serverLoad: (() async throws -> PinsResponse)? = nil,
        serverSync: ServerSync? = nil
    ) {
        self.init(
            defaults: defaults,
            allowLegacyGuestPins: allowLegacyGuestPins,
            initialBinding: initialBinding,
            serverLoad: serverLoad,
            serverSync: serverSync,
            gameAlertsConfig: .live,
            onEventUnpinned: nil,
            now: Date.init
        )
    }

    init(
        defaults: UserDefaults = .standard,
        allowLegacyGuestPins: Bool = true,
        initialBinding: PinAccountBinding? = nil,
        serverLoad: (() async throws -> PinsResponse)? = nil,
        serverSync: ServerSync? = nil,
        gameAlertsConfig: GameAlertsPromptConfig13084,
        onEventUnpinned: (@MainActor (Int) -> Void)? = nil,
        now: @escaping () -> Date = Date.init
    ) {
        self.defaults = defaults
        self.serverLoad = serverLoad ?? { try await APIClient.shared.fetchPins() }
        self.gameAlertsConfig = gameAlertsConfig
        self.now = now
        #if os(iOS) && canImport(ActivityKit)
        self.onEventUnpinned = onEventUnpinned ?? { eventID in
            Task { @MainActor in
                await GameActivityController.shared.stopIfNotManuallyStarted(eventID: eventID)
            }
        }
        #else
        self.onEventUnpinned = onEventUnpinned
        #endif
        // Build 32 shared these keys between guests and accounts. Import only
        // on a device with no remembered account; account pins come from server.
        if !defaults.bool(forKey: "bainluck_pins.guestMigrationDone") {
            if allowLegacyGuestPins {
                for suffix in ["Events", "Futures"] {
                    if let data = defaults.data(forKey: "bainluck_pinned\(suffix)") {
                        defaults.set(data, forKey: "bainluck_pins.guest.\(suffix)")
                    }
                }
            }
            defaults.set(true, forKey: "bainluck_pins.guestMigrationDone")
        }
        self.serverSync = serverSync ?? { type, id, pinned in
            if pinned {
                _ = try await APIClient.shared.addPin(type: type, id: id)
            } else {
                _ = try await APIClient.shared.removePin(type: type, id: id)
            }
        }
        if let initialBinding { bindAccount(initialBinding) }
        else { loadFromDefaults() }
    }

    // MARK: - Public API

    func setAuthenticated(_ authenticated: Bool) {
        isAuthenticated = authenticated
    }

    func isPinned(type: String, id: Int) -> Bool {
        switch type {
        case "event": return pinnedEventIDs.contains(id)
        case "future": return pinnedFuturesIDs.contains(id)
        default: return false
        }
    }

    func canPin(type: String) -> Bool {
        switch type {
        case "event": return savedPins.filter { $0.type == "event" }.count < Self.maxPinsPerType
        case "future": return savedPins.filter { $0.type == "future" }.count < Self.maxPinsPerType
        default: return false
        }
    }

    func isSaving(type: String, id: Int) -> Bool {
        savingKeys.contains(Self.key(type: type, id: id))
    }

    /// Every tap says what happened (#9495). Signed out, the device is the
    /// store, so the local save is the confirmation. Signed in, "Pinned" waits
    /// for the server; a failed save is shown and the local change is undone
    /// so the app never disagrees with the account in silence.
    /// Returns the server save, if one started, so tests can await it.
    @discardableResult
    func togglePin(type: String, id: Int) -> Task<Void, Never>? {
        guard type == "event" || type == "future" else { return nil }
        if usesAccountStorage, binding.userID != nil, !isAuthenticated {
            feedback = PinActionFeedback(message: "Restoring your account. Try again in a moment.", systemImage: "arrow.triangle.2.circlepath", isWarning: true)
            return nil
        }
        let generation = identityGeneration
        let key = Self.key(type: type, id: id)
        guard !savingKeys.contains(key) else {
            feedback = PinActionFeedback(
                message: "Still pinning…",
                systemImage: "arrow.triangle.2.circlepath",
                isWarning: false,
                isPending: true
            )
            return nil
        }

        let alreadyPinned = isPinned(type: type, id: id)

        if alreadyPinned {
            removeLocally(type: type, id: id)
            #if os(iOS)
            UIImpactFeedbackGenerator(style: .light).impactOccurred()
            #endif
            if type == "event" {
                onEventUnpinned?(id)
            }
        } else {
            if usesAccountStorage, binding.userID != nil, loadState != .loaded {
                feedback = PinActionFeedback(message: "Refresh your pinned items before adding another.", systemImage: "bookmark", isWarning: true, managementType: type, managementAlertTitle: "Refresh pinned items")
                return nil
            }
            guard canPin(type: type) else {
                #if os(iOS)
                UINotificationFeedbackGenerator().notificationOccurred(.warning)
                #endif
                feedback = PinActionFeedback(
                    message: Self.limitMessage(type: type, count: savedPins.filter { $0.type == type }.count),
                    systemImage: "exclamationmark.triangle.fill",
                    isWarning: true,
                    managementType: type,
                    managementAlertTitle: "Pin limit reached"
                )
                return nil
            }
            addLocally(type: type, id: id)
            AnonymousFunnelCounts608A.shared.recordFirstFollow()
            #if os(iOS)
            UIImpactFeedbackGenerator(style: .medium).impactOccurred()
            #endif
        }

        mutationRevision += 1
        mutations[SavedPin(type: type, value: id)] = (mutationRevision, !alreadyPinned)
        if isAuthenticated, alreadyPinned { pendingRemovals.insert(SavedPin(type: type, value: id)) }
        saveToDefaults()

        let surface = FirstWeekTelemetry13261.currentSurface
        guard isAuthenticated else {
            feedback = Self.confirmed(removed: alreadyPinned)
            if type == "event", !alreadyPinned {
                enqueueGameAlertsOptInPromptIfEligible(eventID: id, generation: generation)
            }
            AnalyticsService.trackPinItem(
                action: alreadyPinned ? "unpin" : "pin",
                itemType: type,
                itemId: id,
                surface: surface
            )
            return nil
        }

        savingKeys.insert(key)
        feedback = PinActionFeedback(
            message: alreadyPinned ? "Removing…" : "Pinning…",
            systemImage: "bookmark",
            isWarning: false,
            isPending: true
        )
        let serverSync = serverSync
        return Task { @MainActor in
            guard identityGeneration == generation else { return }
            do {
                try await serverSync(type, id, !alreadyPinned)
                guard identityGeneration == generation else { return }
                feedback = Self.confirmed(removed: alreadyPinned)
                if type == "event", !alreadyPinned {
                    await offerGameAlertsOptInPromptIfEligible(eventID: id, generation: generation)
                }
                AnalyticsService.trackPinItem(
                    action: alreadyPinned ? "unpin" : "pin",
                    itemType: type,
                    itemId: id,
                    surface: surface
                )
            } catch {
                guard identityGeneration == generation else { return }
                logger.error("Failed to sync pin to server: \(error)")
                if alreadyPinned {
                    addLocally(type: type, id: id)
                } else {
                    removeLocally(type: type, id: id)
                }
                #if os(iOS)
                UINotificationFeedbackGenerator().notificationOccurred(.error)
                #endif
                feedback = PinActionFeedback(
                    message: alreadyPinned ? "Couldn't remove pin. Try again." : "Couldn't pin. Try again.",
                    systemImage: "exclamationmark.triangle.fill",
                    isWarning: true
                )
            }
            pendingRemovals.remove(SavedPin(type: type, value: id))
            // Only now may the stored cache drop a removed pin (#9875).
            saveToDefaults()
            mutationRevision += 1
            mutations[SavedPin(type: type, value: id)] = (mutationRevision, isPinned(type: type, id: id))
            savingKeys.remove(key)
        }
    }

    /// #13084 (Rulings 212: A, 261: A, 262: A) — contextual opt-in ask shown on
    /// first game pin when notifications have not yet been decided.
    @MainActor
    @discardableResult
    func acceptGameAlertsOptInPrompt() async -> UNAuthorizationStatus {
        gameAlertsOptInPresentation = nil
        let pref = gameAlertsConfig.preference ?? GameAlertsPreference13083.shared
        if let requester = gameAlertsConfig.requestPermission {
            return await pref.optInAndRequestPermission(requestPermission: requester)
        }
        return await pref.optInAndRequestPermission()
    }

    @MainActor
    func declineGameAlertsOptInPrompt() {
        gameAlertsOptInPresentation = nil
        let pref = gameAlertsConfig.preference ?? GameAlertsPreference13083.shared
        pref.declinePinPrompt()
    }

    private func enqueueGameAlertsOptInPromptIfEligible(eventID: Int, generation: UUID) {
        pendingGameAlertsPromptTask?.cancel()
        pendingGameAlertsPromptTask = Task { @MainActor [weak self] in
            await self?.offerGameAlertsOptInPromptIfEligible(eventID: eventID, generation: generation)
        }
    }

    @MainActor
    private func offerGameAlertsOptInPromptIfEligible(eventID: Int, generation: UUID) async {
        let pref = gameAlertsConfig.preference ?? GameAlertsPreference13083.shared
        guard identityGeneration == generation,
              pref.shouldOfferPinPrompt,
              gameAlertsOptInPresentation == nil else { return }
        let checkStatus = gameAlertsConfig.authorizationStatus ?? {
            await NotificationManager.shared.notificationAuthorizationStatus()
        }
        let status = await checkStatus()
        guard !Task.isCancelled,
              identityGeneration == generation,
              pref.shouldOfferPinPrompt,
              gameAlertsOptInPresentation == nil,
              status == .notDetermined else { return }
        gameAlertsOptInPresentation = GameAlertsPinPromptPresentation13084(eventID: eventID)
    }

    static func limitMessage(type: String, count: Int = maxPinsPerType) -> String {
        let noun = type == "future" ? "markets" : "games"
        return "You already have \(count) pinned \(noun). Unpin one in My Stuff."
    }

    private static func confirmed(removed: Bool) -> PinActionFeedback {
        PinActionFeedback(
            message: removed ? "Removed from My Stuff" : "Pinned to My Stuff",
            systemImage: removed ? "bookmark.slash.fill" : "bookmark.fill",
            isWarning: false
        )
    }

    private static func key(type: String, id: Int) -> String { "\(type):\(id)" }

    @MainActor
    func loadPins() async {
        if isAuthenticated {
            await loadFromServer()
        } else {
            loadFromDefaults()
        }
    }

    /// Silent throttled cross-device refresh for foreground activation, My Stuff open,
    /// and manual pull-to-refresh. Skips guests and in-flight local pin mutations (`savingKeys`
    /// / `pendingRemovals`), coalesces concurrent callers onto the active refresh task so waiting
    /// screens observe the updated pins, and throttles calls within `minimumInterval` (unless
    /// `force` is true). Keeps `loadState == .loaded` and existing pins intact on transient errors
    /// so the UI never flickers.
    @MainActor
    @discardableResult
    func refreshPinsIfStale(
        minimumInterval: TimeInterval = PinManager.crossDeviceRefreshMinInterval,
        force: Bool = false
    ) async -> Bool {
        guard isAuthenticated else {
            return false
        }
        if let activeTask = inFlightRefreshTask {
            return await activeTask.value
        }
        guard savingKeys.isEmpty,
              pendingRemovals.isEmpty else {
            return false
        }
        if !force,
           let last = lastServerSyncAt,
           now().timeIntervalSince(last) < minimumInterval {
            return false
        }
        let token = UUID()
        let generation = identityGeneration
        inFlightRefreshID = token
        let task = Task { @MainActor [weak self] () -> Bool in
            guard let self else { return false }
            defer {
                if self.inFlightRefreshID == token {
                    self.inFlightRefreshTask = nil
                    self.inFlightRefreshID = nil
                }
            }
            if self.loadState != .loaded {
                await self.loadFromServer()
                guard self.identityGeneration == generation else { return false }
                return self.loadState == .loaded
            }
            let revision = self.mutationRevision
            let request = UUID()
            self.loadRequest = request
            do {
                let pins = try await self.serverLoad()
                guard self.identityGeneration == generation, self.loadRequest == request else { return false }
                let previousPinnedEventIDs = self.pinnedEventIDs
                self.orderedEventIDs = Self.dedupPreservingOrder(pins.events)
                self.pinnedEventIDs = Set(self.orderedEventIDs)
                self.orderedFuturesIDs = Self.dedupPreservingOrder(pins.futures)
                self.pinnedFuturesIDs = Set(self.orderedFuturesIDs)
                let pendingEdits = self.mutations
                    .filter { $0.value.revision > revision || self.savingKeys.contains($0.key.id) }
                    .sorted { $0.value.revision < $1.value.revision }
                for (pin, mutation) in pendingEdits {
                    if mutation.pinned { self.addLocally(type: pin.type, id: pin.value) }
                    else { self.removeLocally(type: pin.type, id: pin.value) }
                }
                self.saveToDefaults()
                self.lastServerSyncAt = self.now()
                self.notifyUnpinnedEvents(previousPinnedEventIDs.subtracting(self.pinnedEventIDs))
                return true
            } catch {
                guard self.identityGeneration == generation, self.loadRequest == request else { return false }
                logger.error("Failed to refresh pins from server: \(error)")
                return false
            }
        }
        inFlightRefreshTask = task
        return await task.value
    }

    /// Kept for existing callers. Account binding never uploads a shared cache.
    @MainActor
    func syncLocalToServer() async {
        await loadPins()
    }

    // MARK: - Private

    private func addLocally(type: String, id: Int) {
        switch type {
        case "event":
            pinnedEventIDs.insert(id)
            if id > 0, !orderedEventIDs.contains(id) { orderedEventIDs.append(id) }
        case "future":
            pinnedFuturesIDs.insert(id)
            if id > 0, !orderedFuturesIDs.contains(id) { orderedFuturesIDs.append(id) }
        default: break
        }
    }

    private func removeLocally(type: String, id: Int) {
        switch type {
        case "event":
            pinnedEventIDs.remove(id)
            orderedEventIDs.removeAll { $0 == id }
        case "future":
            pinnedFuturesIDs.remove(id)
            orderedFuturesIDs.removeAll { $0 == id }
        default: break
        }
    }

    /// Ruling 208-A — the remembered account's pinned game ids, read only, so
    /// Siri can prefer a pinned team when a spoken name fits two non-pro teams.
    /// Same keys `bindAccount` reads; nothing is written, listed or spoken.
    nonisolated static func storedEventIDs(
        defaults: UserDefaults = .standard,
        userID: String? = APIClient.persistedLastKnownUserId()
    ) -> Set<Int> {
        let key = "bainluck_pins.\(userID.map { "user.\($0)" } ?? "guest").Events"
        guard let data = defaults.data(forKey: key),
              let ids = try? JSONDecoder().decode([Int].self, from: data) else { return [] }
        return Set(ids)
    }

    private func loadFromDefaults() {
        if let data = defaults.data(forKey: eventsKey),
           let ids = try? JSONDecoder().decode([Int].self, from: data) {
            orderedEventIDs = Self.dedupPreservingOrder(ids)
            pinnedEventIDs = Set(orderedEventIDs)
        } else {
            orderedEventIDs = []
            pinnedEventIDs = []
        }
        if let data = defaults.data(forKey: futuresKey),
           let ids = try? JSONDecoder().decode([Int].self, from: data) {
            orderedFuturesIDs = Self.dedupPreservingOrder(ids)
            pinnedFuturesIDs = Set(orderedFuturesIDs)
        } else {
            orderedFuturesIDs = []
            pinnedFuturesIDs = []
        }
    }

    /// A removal the server has not confirmed is still a saved pin on disk: a
    /// cold restart whose first load fails must find it, not lose it (#9875).
    private func saveToDefaults() {
        func removing(_ type: String) -> [Int] { pendingRemovals.filter { $0.type == type }.map(\.value) }
        let events = Self.dedupPreservingOrder(
            Self.reconcileOrder(ordered: orderedEventIDs, set: pinnedEventIDs) + removing("event")
        )
        if let data = try? JSONEncoder().encode(events) {
            defaults.set(data, forKey: eventsKey)
        }
        let futures = Self.dedupPreservingOrder(
            Self.reconcileOrder(ordered: orderedFuturesIDs, set: pinnedFuturesIDs) + removing("future")
        )
        if let data = try? JSONEncoder().encode(futures) {
            defaults.set(data, forKey: futuresKey)
        }
    }

    @MainActor
    private func loadFromServer() async {
        let generation = identityGeneration
        let revision = mutationRevision
        let request = UUID()
        loadRequest = request
        loadState = .loading
        do {
            let pins = try await serverLoad()
            guard identityGeneration == generation, loadRequest == request else { return }
            let previousPinnedEventIDs = pinnedEventIDs
            // Keep unrelated server pins while preserving edits made during this
            // read. Dropping the entire response would hide those other pins.
            orderedEventIDs = Self.dedupPreservingOrder(pins.events)
            pinnedEventIDs = Set(orderedEventIDs)
            orderedFuturesIDs = Self.dedupPreservingOrder(pins.futures)
            pinnedFuturesIDs = Set(orderedFuturesIDs)
            let pendingEdits = mutations
                .filter { $0.value.revision > revision || savingKeys.contains($0.key.id) }
                .sorted { $0.value.revision < $1.value.revision }
            for (pin, mutation) in pendingEdits {
                if mutation.pinned { addLocally(type: pin.type, id: pin.value) }
                else { removeLocally(type: pin.type, id: pin.value) }
            }
            saveToDefaults()
            loadState = .loaded
            lastServerSyncAt = now()
            notifyUnpinnedEvents(previousPinnedEventIDs.subtracting(pinnedEventIDs))
        } catch {
            guard identityGeneration == generation, loadRequest == request else { return }
            logger.error("Failed to load pins from server: \(error)")
            loadState = .failed
        }
    }
}
