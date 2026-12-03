#if os(iOS) && canImport(ActivityKit)
import ActivityKit
import Combine
import Foundation
import UIKit

struct GameActivityRecord {
    let id: String
    let eventID: Int
    let snapshot: GameActivitySnapshot
}

/// Injected boundary keeps orchestration tests independent of ActivityKit/device state.
@MainActor protocol GameActivityServing {
    var isEnabled: Bool { get }
    var records: [GameActivityRecord] { get }
    func request(_ snapshot: GameActivitySnapshot, staleDate: Date) throws
    func update(id: String, snapshot: GameActivitySnapshot, staleDate: Date) async
    func end(id: String, final: GameActivitySnapshot?) async
}

@MainActor private final class SystemGameActivityService: GameActivityServing {
    var isEnabled: Bool { ActivityAuthorizationInfo().areActivitiesEnabled }
    private var activities: [Activity<GameActivityAttributes>] {
        Activity<GameActivityAttributes>.activities.filter {
            $0.activityState == .active || $0.activityState == .stale
        }
    }
    var records: [GameActivityRecord] {
        activities.map { GameActivityRecord(id: $0.id, eventID: $0.attributes.eventID,
                                            snapshot: $0.content.state.snapshot) }
    }
    func request(_ snapshot: GameActivitySnapshot, staleDate: Date) throws {
        let registration = GameActivityRegistrationCoordinator.shared
        let attributes = GameActivityAttributes(eventID: snapshot.eventID)
        let content = ActivityContent(state: GameActivityAttributes.ContentState(snapshot: snapshot), staleDate: staleDate)
        if registration.canRequestPushToken {
            do {
                let activity = try Activity<GameActivityAttributes>.request(
                    attributes: attributes, content: content, pushType: .token)
                registration.observe(activity)
                return
            } catch {
                // Registration capability must never remove account-free foreground following.
            }
        }
        _ = try Activity<GameActivityAttributes>.request(
            attributes: attributes, content: content, pushType: nil)
    }

    func update(id: String, snapshot: GameActivitySnapshot, staleDate: Date) async {
        guard let activity = activities.first(where: { $0.id == id }) else { return }
        await activity.update(ActivityContent(state: .init(snapshot: snapshot), staleDate: staleDate))
    }
    func end(id: String, final: GameActivitySnapshot?) async {
        GameActivityRegistrationCoordinator.shared.stop(id: id)
        guard let activity = activities.first(where: { $0.id == id }) else { return }
        let content = final.map { ActivityContent(state: GameActivityAttributes.ContentState(snapshot: $0), staleDate: nil) }
        await activity.end(content, dismissalPolicy: final == nil ? .immediate : .default)
    }
}

/// One explicit game. Signed-in push registration is optional; foreground delivery remains available.
@MainActor final class GameActivityController: ObservableObject {
    static let shared = GameActivityController()
    @Published private(set) var activeEventIDs: Set<Int> = []
    @Published private(set) var isBusy = false
    @Published private var feedback: (eventID: Int, message: String)?
    @Published private(set) var isEnabled = false
    private let service: any GameActivityServing
    private let isForeground: () -> Bool
    private let hasPushUpdates: () -> Bool
    private let now: () -> Date
    private let defaults: UserDefaults
    private var activationObserver: AnyCancellable?
    private var pendingSnapshot: (snapshot: GameActivitySnapshot, generation: Int)?
    private var pendingStops: Set<Int> = []
    private var pendingStale: [Int: Int] = [:]
    private var viewingEventID: Int?
    private var viewingGeneration = 0
    private var manuallyStartedEventIDs: Set<Int> = []
    private static let manuallyStartedKey = "bainluck.liveActivity.manuallyStartedEventIDs.v1"
    private struct ObservationFence {
        var score: Date?
        var probability: Date?
    }
    // Fences are delivery metadata, never clocks attached to an undated value.
    private var observationFences: [String: ObservationFence] = [:]

    convenience init() {
        self.init(service: SystemGameActivityService(),
                  isForeground: { UIApplication.shared.applicationState == .active },
                  hasPushUpdates: {
                      GameActivityRegistrationCoordinator.shared.canRequestPushToken
                          || LiveActivityPushStartCoordinator254A.shared.hasAnyDeviceRegisteredActivity
                  })
    }
    init(service: any GameActivityServing, isForeground: @escaping () -> Bool,
         hasPushUpdates: @escaping () -> Bool = { false },
         now: @escaping () -> Date = Date.init,
         notificationCenter: NotificationCenter = .default,
         defaults: UserDefaults = .standard) {
        self.service = service
        self.isForeground = isForeground
        self.hasPushUpdates = hasPushUpdates
        self.now = now
        self.defaults = defaults
        self.manuallyStartedEventIDs = Set(defaults.array(forKey: Self.manuallyStartedKey) as? [Int] ?? [])
        reconcile()
        // A hidden SwiftUI Group has no child lifecycle callbacks. Observe app
        // activation independently so returning from Settings refreshes availability.
        activationObserver = notificationCenter.publisher(for: UIApplication.didBecomeActiveNotification)
            .sink { [weak self] _ in
                Task { @MainActor [weak self] in
                    GameActivityRegistrationCoordinator.shared.foregroundActivated()
                    self?.reconcile()
                }
            }
    }

    func reconcile() {
        isEnabled = service.isEnabled
        let records = service.records
        activeEventIDs = Set(records.map(\.eventID))
        let prunedManual = manuallyStartedEventIDs.intersection(activeEventIDs)
        if prunedManual != manuallyStartedEventIDs {
            manuallyStartedEventIDs = prunedManual
            saveManuallyStartedEventIDs()
        }
        let activeIDs = Set(records.map(\.id))
        observationFences = observationFences.filter { activeIDs.contains($0.key) }
        for record in records { rememberClocks(record.snapshot, id: record.id) }
    }

    private func saveManuallyStartedEventIDs() {
        if manuallyStartedEventIDs.isEmpty {
            defaults.removeObject(forKey: Self.manuallyStartedKey)
        } else {
            defaults.set(Array(manuallyStartedEventIDs).sorted(), forKey: Self.manuallyStartedKey)
        }
    }

    /// The consumer supplies its event even before its view task begins.
    func status(for eventID: Int) -> String? {
        guard eventID > 0, feedback?.eventID == eventID else { return nil }
        return feedback?.message
    }

    private func setStatus(_ message: String, for eventID: Int, completion: Bool = false) {
        // Ending an activity still completes after departure, but its feedback
        // must not replace the newly viewed game's operation feedback.
        if completion, let viewingEventID, viewingEventID != eventID { return }
        feedback = (eventID, message)
    }

    func beginViewing(eventID: Int) {
        guard isForeground(), eventID > 0 else { return }
        if viewingEventID != eventID {
            viewingGeneration += 1
            viewingEventID = eventID
            if feedback?.eventID != eventID { feedback = nil }
            pendingSnapshot = nil
        }
    }

    /// Invalidate synchronously, before a view's asynchronous teardown can race
    /// with a queued update. A later appearance must acquire a new generation.
    /// When server push updates are active for this signed-in session (#10542 / #12999),
    /// leaving the app does not immediately force the activity stale; the observation
    /// staleDate (score clock + 6 min) stays in force while pushes run.
    func endViewing(eventID: Int) {
        guard viewingEventID == eventID else { return }
        let generation = invalidateViewing(eventID: eventID)
        guard !hasPushUpdates() else { return }
        Task { await self.applyStale(eventID: eventID, generation: generation) }
    }

    func start(snapshot: GameActivitySnapshot) {
        guard !isBusy else { return }
        reconcile()
        guard isForeground() else { setStatus("Open the app to start a Live Activity.", for: snapshot.eventID); return }
        guard isEnabled else { setStatus("Live Activities are unavailable or disabled in Settings.", for: snapshot.eventID); return }
        guard snapshot.eventID > 0, !snapshot.isTerminal else {
            setStatus("A finished or unavailable game cannot start a Live Activity.", for: snapshot.eventID)
            return
        }
        guard service.records.isEmpty else {
            setStatus(activeEventIDs == [snapshot.eventID]
                ? "This game already has a Live Activity."
                : "Stop the existing game's Live Activity before starting this game.",
                for: snapshot.eventID)
            return
        }
        do {
            try service.request(snapshot, staleDate: staleDate(for: snapshot))
            manuallyStartedEventIDs.insert(snapshot.eventID)
            saveManuallyStartedEventIDs()
            beginViewing(eventID: snapshot.eventID)
            // #12827: success needs no sentence; the button now reads "Stop Live Activity".
            feedback = nil
            AnalyticsService.trackLiveActivityAction(
                action: "start",
                eventId: snapshot.eventID,
                outcome: "started"
            )
        } catch {
            setStatus("Couldn't start the Live Activity. Try again.", for: snapshot.eventID)
            AnalyticsService.trackLiveActivityAction(
                action: "start",
                eventId: snapshot.eventID,
                outcome: "failed"
            )
        }
        reconcile()
    }

    func update(snapshot: GameActivitySnapshot) async {
        await update(snapshot: snapshot, generation: viewingGeneration)
    }

    private func update(snapshot: GameActivitySnapshot, generation: Int) async {
        guard eligible(eventID: snapshot.eventID, generation: generation), !Task.isCancelled else { return }
        reconcile()
        let matches = service.records.filter { $0.eventID == snapshot.eventID }
        guard !matches.isEmpty else { return }
        if isBusy {
            guard matches.contains(where: {
                canAdopt(snapshot, after: $0.snapshot, fence: observationFences[$0.id])
            }) else { return }
            if pendingSnapshot.map({ canAdopt(snapshot, after: $0.snapshot) }) ?? true {
                pendingSnapshot = (snapshot, generation)
                for record in matches { rememberClocks(snapshot, id: record.id) }
            }
            return
        }
        isBusy = true
        for record in matches {
            guard !Task.isCancelled, eligible(eventID: snapshot.eventID, generation: generation),
                  canAdopt(snapshot, after: record.snapshot, fence: observationFences[record.id]) else { continue }
            rememberClocks(snapshot, id: record.id)
            if snapshot.isTerminal {
                await service.end(id: record.id, final: snapshot)
                setStatus("Game finished. The Live Activity has ended.", for: snapshot.eventID, completion: true)
                // #12304 — following a game to its final is a good moment.
                if snapshot.isFinal { ReviewPromptSignals12304.shared.recordGoodMoment() }
            } else {
                await service.update(id: record.id, snapshot: snapshot, staleDate: staleDate(for: snapshot))
            }
        }
        await finishOperation()
    }

    func stop(eventID: Int) async {
        manuallyStartedEventIDs.remove(eventID)
        saveManuallyStartedEventIDs()
        if pendingSnapshot?.snapshot.eventID == eventID { pendingSnapshot = nil }
        if isBusy { pendingStops.insert(eventID); return }
        isBusy = true
        var stoppedAny = false
        for record in service.records where record.eventID == eventID {
            await service.end(id: record.id, final: nil)
            stoppedAny = true
        }
        if stoppedAny {
            AnalyticsService.trackLiveActivityAction(
                action: "stop",
                eventId: eventID,
                outcome: "stopped"
            )
        }
        setStatus("Live Activity stopped.", for: eventID, completion: true)
        await finishOperation()
    }

    /// #14357 — Unpinning a game ends its Lock Screen Live Activity unless the reader started
    /// that card by hand from the game's page without relying on the pin.
    func stopIfNotManuallyStarted(eventID: Int) async {
        guard eventID > 0 else { return }
        reconcile()
        guard !manuallyStartedEventIDs.contains(eventID) else { return }
        await stop(eventID: eventID)
    }

    /// Suspension never implies that a later server update will arrive.
    func markStale(eventID: Int) async {
        let generation = invalidateViewing(eventID: eventID)
        await applyStale(eventID: eventID, generation: generation)
    }

    private func invalidateViewing(eventID: Int) -> Int {
        if viewingEventID == eventID {
            viewingGeneration += 1
            viewingEventID = nil
        }
        if pendingSnapshot?.snapshot.eventID == eventID { pendingSnapshot = nil }
        return viewingGeneration
    }

    private func applyStale(eventID: Int, generation: Int) async {
        guard viewingEventID != eventID else { return }
        if isBusy { pendingStale[eventID] = generation; return }
        isBusy = true
        for record in service.records where record.eventID == eventID {
            await service.update(id: record.id, snapshot: record.snapshot, staleDate: now())
        }
        await finishOperation()
    }

    private func finishOperation() async {
        isBusy = false
        reconcile()
        if let id = pendingStops.first {
            pendingStops.remove(id)
            await stop(eventID: id)
        } else if let (id, generation) = pendingStale.first {
            pendingStale.removeValue(forKey: id)
            if viewingEventID != id {
                await applyStale(eventID: id, generation: generation)
            } else { await finishOperation() }
        } else if let pending = pendingSnapshot {
            pendingSnapshot = nil
            // A newer caller's update must not inherit the superseded caller's
            // cancellation (SwiftUI cancels tasks when the snapshot changes).
            Task { await self.update(snapshot: pending.snapshot, generation: pending.generation) }
        }
    }

    private func eligible(eventID: Int, generation: Int) -> Bool {
        isForeground() && viewingEventID == eventID && viewingGeneration == generation
    }

    private func rememberClocks(_ snapshot: GameActivitySnapshot, id: String) {
        var fence = observationFences[id] ?? ObservationFence()
        if let clock = snapshot.scoreObservedAt, fence.score.map({ clock > $0 }) ?? true { fence.score = clock }
        if let clock = snapshot.probabilityObservedAt, fence.probability.map({ clock > $0 }) ?? true { fence.probability = clock }
        observationFences[id] = fence
    }

    /// #10542 step 4, the server's rule (`activitykit_payload.OBSERVATION_MAX_AGE`, #12860):
    /// the activity turns stale when the score has gone unconfirmed this long.
    static let observationMaxAge: TimeInterval = 360

    /// The score's clock decides; the chance's clock decides only when there is no
    /// score (pregame), because the chance prints its own age. A shown number with no
    /// clock, or a clock from the future, is stale now. It was the older of both clocks
    /// + 120 s, which turned a 20-second-old score orange behind an older chance.
    private func staleDate(for snapshot: GameActivitySnapshot) -> Date {
        let current = now()
        let hasScore = snapshot.homeScore != nil || snapshot.awayScore != nil
        let hasChance = snapshot.homeRenderedPercent != nil
        if (hasScore && snapshot.scoreObservedAt == nil) || (hasChance && snapshot.probabilityObservedAt == nil) {
            return current
        }
        guard let clock = hasScore ? snapshot.scoreObservedAt : hasChance ? snapshot.probabilityObservedAt : nil,
              clock <= current else { return current }
        return clock.addingTimeInterval(Self.observationMaxAge)
    }

    private func canAdopt(_ candidate: GameActivitySnapshot, after previous: GameActivitySnapshot,
                          fence: ObservationFence? = nil) -> Bool {
        guard candidate.eventID == previous.eventID else { return false }
        guard !previous.isTerminal || candidate.isTerminal else { return false }
        // Terminal lifecycle authority wins over price/score delivery age. Keep
        // the final's real clock even when it is older; never fabricate a newer one.
        if candidate.isTerminal { return true }
        for (before, after) in [(fence?.score ?? previous.scoreObservedAt, candidate.scoreObservedAt),
                                (fence?.probability ?? previous.probabilityObservedAt, candidate.probabilityObservedAt)] {
            if let before, let after, after < before { return false }
        }
        return true
    }
}
#endif
