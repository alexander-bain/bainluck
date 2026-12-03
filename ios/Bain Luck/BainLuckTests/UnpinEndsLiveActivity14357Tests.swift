#if os(iOS) && canImport(ActivityKit)
import XCTest
@testable import Bain_Luck

@MainActor private final class UnpinMockGameActivityService14357: GameActivityServing {
    var isEnabled = true
    var records: [GameActivityRecord] = []
    var endedIDs: [String] = []

    func request(_ snapshot: GameActivitySnapshot, staleDate: Date) throws {
        records.append(GameActivityRecord(id: "activity-\(snapshot.eventID)", eventID: snapshot.eventID, snapshot: snapshot))
    }

    func update(id: String, snapshot: GameActivitySnapshot, staleDate: Date) async {}

    func end(id: String, final: GameActivitySnapshot?) async {
        endedIDs.append(id)
        records.removeAll { $0.id == id }
    }
}

@MainActor
final class UnpinEndsLiveActivity14357Tests: XCTestCase {

    private func makeDefaults() -> (UserDefaults, String) {
        let suite = "UnpinEndsLiveActivity14357Tests.\(UUID().uuidString)"
        let defaults = UserDefaults(suiteName: suite)!
        return (defaults, suite)
    }

    private func makeSnapshot(eventID: Int) throws -> GameActivitySnapshot {
        try XCTUnwrap(GameActivitySnapshot(
            eventID: eventID,
            homeTeam: "Boston Celtics",
            awayTeam: "Los Angeles Lakers",
            status: "live",
            homeScore: 68,
            awayScore: 64,
            homeProbability: 0.61,
            sport: "basketball_nba"
        ))
    }

    func testUnpinningEventEndsItsPinStartedLiveActivity() async throws {
        let (defaults, suite) = makeDefaults()
        defer { defaults.removePersistentDomain(forName: suite) }

        let service = UnpinMockGameActivityService14357()
        let eventID = 15357221
        let snap = try makeSnapshot(eventID: eventID)
        // System/push-started Live Activity for a pinned game (not manually started via controller.start)
        service.records = [GameActivityRecord(id: "push-activity-\(eventID)", eventID: eventID, snapshot: snap)]

        let controller = GameActivityController(
            service: service,
            isForeground: { true },
            defaults: defaults
        )
        XCTAssertTrue(controller.activeEventIDs.contains(eventID))

        var unpinnedEvents: [Int] = []
        let unpinExpectation = expectation(description: "unpin ends Live Activity")
        let pinManager = PinManager(
            defaults: defaults,
            allowLegacyGuestPins: false,
            initialBinding: PinAccountBinding(userID: nil, authenticated: false),
            gameAlertsConfig: GameAlertsPromptConfig13084(preference: nil, authorizationStatus: { .notDetermined }, requestPermission: { .notDetermined }),
            onEventUnpinned: { id in
                unpinnedEvents.append(id)
                Task { @MainActor in
                    await controller.stopIfNotManuallyStarted(eventID: id)
                    unpinExpectation.fulfill()
                }
            }
        )

        // Pin, then unpin the game.
        pinManager.togglePin(type: "event", id: eventID)
        XCTAssertTrue(pinManager.isPinned(type: "event", id: eventID))

        pinManager.togglePin(type: "event", id: eventID)
        await fulfillment(of: [unpinExpectation], timeout: 2.0)

        XCTAssertFalse(pinManager.isPinned(type: "event", id: eventID))
        XCTAssertEqual(unpinnedEvents, [eventID])
        XCTAssertEqual(service.endedIDs, ["push-activity-\(eventID)"])
        XCTAssertTrue(service.records.isEmpty)
        XCTAssertFalse(controller.activeEventIDs.contains(eventID))
    }

    func testUnpinningDoesNotEndManuallyStartedCardWithoutPin() async throws {
        let (defaults, suite) = makeDefaults()
        defer { defaults.removePersistentDomain(forName: suite) }

        let service = UnpinMockGameActivityService14357()
        let eventID = 15357171
        let snap = try makeSnapshot(eventID: eventID)

        let controller = GameActivityController(
            service: service,
            isForeground: { true },
            defaults: defaults
        )
        controller.start(snapshot: snap)
        XCTAssertEqual(service.records.count, 1)

        await controller.stopIfNotManuallyStarted(eventID: eventID)

        XCTAssertTrue(service.endedIDs.isEmpty, "Manually started Live Activity must not be ended by unpinning")
        XCTAssertEqual(service.records.count, 1)
        XCTAssertTrue(controller.activeEventIDs.contains(eventID))
    }

    func testUnpinningMarketDoesNotStopEventLiveActivity() async throws {
        let (defaults, suite) = makeDefaults()
        defer { defaults.removePersistentDomain(forName: suite) }

        var triggered = false
        let pinManager = PinManager(
            defaults: defaults,
            allowLegacyGuestPins: false,
            initialBinding: PinAccountBinding(userID: nil, authenticated: false),
            gameAlertsConfig: GameAlertsPromptConfig13084(preference: nil, authorizationStatus: { .notDetermined }, requestPermission: { .notDetermined }),
            onEventUnpinned: { _ in triggered = true }
        )

        pinManager.togglePin(type: "future", id: 86832)
        pinManager.togglePin(type: "future", id: 86832)
        XCTAssertFalse(triggered, "Unpinning a futures market must not fire event Live Activity stop")
    }
}
#endif
