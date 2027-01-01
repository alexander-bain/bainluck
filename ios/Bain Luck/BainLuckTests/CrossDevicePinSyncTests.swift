import SwiftUI
import UIKit
import XCTest
@testable import Bain_Luck

@MainActor
final class CrossDevicePinSyncTests: XCTestCase {
    private struct TransientFailure: Error {}

    private var defaults: UserDefaults!
    private var suite = ""

    override func setUp() {
        super.setUp()
        suite = "CrossDevicePinSync.\(UUID().uuidString)"
        defaults = UserDefaults(suiteName: suite)!
    }

    override func tearDown() {
        defaults.removePersistentDomain(forName: suite)
        defaults = nil
        super.tearDown()
    }

    private func bind(_ manager: PinManager, _ id: String?, authenticated: Bool = true) {
        manager.bindAccount(PinAccountBinding(userID: id, authenticated: authenticated))
    }

    // 1. Cross-device server additions and removals sync silently on foreground / My Stuff refresh,
    //    keeping Watch wire order updated, loadState == .loaded, and calling onEventUnpinned.
    func testCrossDeviceAdditionsAndRemovalsSyncAndUpdateWatchOrder() async {
        var clock = Date(timeIntervalSince1970: 1_800_000_000)
        var serverPins = PinsResponse(events: [10, 11], futures: [100])
        var unpinnedEvents: [Int] = []
        var loadCalls = 0

        let manager = PinManager(
            defaults: defaults,
            serverLoad: {
                loadCalls += 1
                return serverPins
            },
            serverSync: { _, _, _ in },
            gameAlertsConfig: .live,
            onEventUnpinned: { eventID in
                unpinnedEvents.append(eventID)
            },
            now: { clock }
        )
        bind(manager, "user-sync-1")
        await manager.loadPins()
        XCTAssertEqual(loadCalls, 1)
        XCTAssertEqual(manager.loadState, .loaded)
        XCTAssertEqual(manager.orderedEventIDs, [10, 11])
        XCTAssertEqual(manager.orderedFuturesIDs, [100])
        XCTAssertEqual(
            manager.watchPinItems12640.map(\.id),
            [10, 11, 100]
        )

        // Another device removes event 11, adds event 20 in front, and replaces future 100 with 200.
        serverPins = PinsResponse(events: [20, 10], futures: [200])
        clock = clock.addingTimeInterval(PinManager.crossDeviceRefreshMinInterval + 1)

        let refreshed = await manager.refreshPinsIfStale()
        XCTAssertTrue(refreshed)
        XCTAssertEqual(loadCalls, 2)
        XCTAssertEqual(manager.loadState, .loaded)
        XCTAssertEqual(manager.orderedEventIDs, [20, 10])
        XCTAssertEqual(manager.pinnedEventIDs, [10, 20])
        XCTAssertEqual(manager.orderedFuturesIDs, [200])
        XCTAssertEqual(manager.pinnedFuturesIDs, [200])
        XCTAssertEqual(
            manager.watchPinItems12640.map { "\($0.kind.rawValue):\($0.id)" },
            ["event:20", "event:10", "future:200"]
        )
        XCTAssertEqual(unpinnedEvents, [11], "Remote event removal must trigger onEventUnpinned")
    }

    // 2. Minimum 15s throttle, force: true bypass (pull-to-refresh), and guest skip.
    func testThrottleForceBypassAndGuestSkip() async {
        var clock = Date(timeIntervalSince1970: 1_800_000_000)
        var loadCalls = 0
        var serverPins = PinsResponse(events: [10], futures: [])

        let manager = PinManager(
            defaults: defaults,
            serverLoad: {
                loadCalls += 1
                return serverPins
            },
            serverSync: { _, _, _ in },
            gameAlertsConfig: .live,
            now: { clock }
        )

        // Guest (unauthenticated) never hits server.
        bind(manager, nil, authenticated: false)
        let guestRefresh = await manager.refreshPinsIfStale(force: true)
        XCTAssertFalse(guestRefresh)
        XCTAssertEqual(loadCalls, 0)

        // Authenticated cold load sets lastServerSyncAt.
        bind(manager, "user-throttle")
        await manager.loadPins()
        XCTAssertEqual(loadCalls, 1)

        // Within 15s -> throttled.
        serverPins = PinsResponse(events: [10, 20], futures: [])
        clock = clock.addingTimeInterval(PinManager.crossDeviceRefreshMinInterval - 1)
        let throttledRefresh = await manager.refreshPinsIfStale()
        XCTAssertFalse(throttledRefresh)
        XCTAssertEqual(loadCalls, 1)
        XCTAssertEqual(manager.orderedEventIDs, [10])

        // force: true (pull-to-refresh) bypasses throttle immediately.
        let forcedRefresh = await manager.refreshPinsIfStale(force: true)
        XCTAssertTrue(forcedRefresh)
        XCTAssertEqual(loadCalls, 2)
        XCTAssertEqual(manager.orderedEventIDs, [10, 20])

        // Advance >= 15s -> normal foreground refresh runs.
        serverPins = PinsResponse(events: [20, 30], futures: [300])
        clock = clock.addingTimeInterval(PinManager.crossDeviceRefreshMinInterval)
        let staleRefresh = await manager.refreshPinsIfStale()
        XCTAssertTrue(staleRefresh)
        XCTAssertEqual(loadCalls, 3)
        XCTAssertEqual(manager.orderedEventIDs, [20, 30])
        XCTAssertEqual(manager.orderedFuturesIDs, [300])
    }

    // 3. In-flight savingKeys / local mutations are never clobbered by background refresh.
    func testInFlightSavingKeysAndMidReadLocalToggleAreProtected() async {
        var clock = Date(timeIntervalSince1970: 1_800_000_000)
        var loadCalls = 0
        var serverPins = PinsResponse(events: [10], futures: [])
        var releaseSync: CheckedContinuation<Void, Never>?
        var releaseLoad: CheckedContinuation<Void, Never>?
        var holdNextLoad = false
        let loadStarted = expectation(description: "background refresh serverLoad entered")
        var signalLoadStarted = false

        let manager = PinManager(
            defaults: defaults,
            serverLoad: {
                loadCalls += 1
                if holdNextLoad {
                    holdNextLoad = false
                    await withCheckedContinuation { cont in
                        releaseLoad = cont
                        if signalLoadStarted {
                            signalLoadStarted = false
                            loadStarted.fulfill()
                        }
                    }
                }
                return serverPins
            },
            serverSync: { _, _, _ in
                await withCheckedContinuation { cont in
                    releaseSync = cont
                }
            },
            gameAlertsConfig: .live,
            now: { clock }
        )
        bind(manager, "user-inflight")
        await manager.loadPins()
        XCTAssertEqual(loadCalls, 1)
        XCTAssertEqual(manager.orderedEventIDs, [10])

        // (a) While togglePin is in flight (savingKeys non-empty), refreshPinsIfStale skips immediately.
        let toggleTask = manager.togglePin(type: "event", id: 20)
        XCTAssertTrue(manager.savingKeys.contains("event:20"))
        XCTAssertTrue(manager.isPinned(type: "event", id: 20))
        serverPins = PinsResponse(events: [10, 99], futures: [])
        clock = clock.addingTimeInterval(PinManager.crossDeviceRefreshMinInterval + 10)
        let inflightRefresh = await manager.refreshPinsIfStale(force: true)
        XCTAssertFalse(inflightRefresh, "Must skip refresh while savingKeys is non-empty")
        XCTAssertEqual(loadCalls, 1)
        XCTAssertTrue(manager.isPinned(type: "event", id: 20), "Optimistic local pin must stay intact")

        let syncDeadline = Date().addingTimeInterval(2.0)
        while releaseSync == nil && Date() < syncDeadline {
            try? await Task.sleep(for: .milliseconds(10))
        }
        XCTAssertNotNil(releaseSync, "serverSync should have entered")
        releaseSync?.resume()
        releaseSync = nil
        await toggleTask?.value
        XCTAssertTrue(manager.savingKeys.isEmpty)

        // (b) Local toggle started WHILE a background refresh read is suspended wins over stale snapshot,
        //     while unrelated cross-device additions (event 99) still merge in cleanly.
        holdNextLoad = true
        signalLoadStarted = true
        serverPins = PinsResponse(events: [10, 99], futures: [])
        let refreshTask = Task { await manager.refreshPinsIfStale(force: true) }
        await fulfillment(of: [loadStarted], timeout: 2.0)
        let midReadToggle = manager.togglePin(type: "event", id: 30)
        XCTAssertTrue(manager.isPinned(type: "event", id: 30))
        XCTAssertNotNil(releaseLoad, "serverLoad continuation must be waiting before resume")
        releaseLoad?.resume()
        releaseLoad = nil
        let didRefresh = await refreshTask.value
        XCTAssertTrue(didRefresh)
        XCTAssertTrue(manager.isPinned(type: "event", id: 99), "Unrelated cross-device pin 99 must merge")
        XCTAssertTrue(manager.isPinned(type: "event", id: 30), "Mid-read local toggle 30 must not be clobbered")
        let midSyncDeadline = Date().addingTimeInterval(2.0)
        while releaseSync == nil && Date() < midSyncDeadline {
            try? await Task.sleep(for: .milliseconds(10))
        }
        XCTAssertNotNil(releaseSync, "mid-read serverSync should have entered")
        releaseSync?.resume()
        releaseSync = nil
        await midReadToggle?.value
    }

    // 4. Transient network failure during background refresh preserves .loaded state and existing pins.
    func testBackgroundRefreshErrorKeepsLoadedStateAndPinsIntact() async {
        var clock = Date(timeIntervalSince1970: 1_800_000_000)
        var shouldFail = false
        let manager = PinManager(
            defaults: defaults,
            serverLoad: {
                if shouldFail { throw TransientFailure() }
                return PinsResponse(events: [10, 11], futures: [100])
            },
            serverSync: { _, _, _ in },
            gameAlertsConfig: .live,
            now: { clock }
        )
        bind(manager, "user-error")
        await manager.loadPins()
        XCTAssertEqual(manager.loadState, .loaded)

        shouldFail = true
        clock = clock.addingTimeInterval(PinManager.crossDeviceRefreshMinInterval + 1)
        let failedRefresh = await manager.refreshPinsIfStale()
        XCTAssertFalse(failedRefresh)
        XCTAssertEqual(manager.loadState, .loaded, "Transient background error must not flip loadState away from .loaded")
        XCTAssertEqual(manager.orderedEventIDs, [10, 11])
        XCTAssertEqual(manager.orderedFuturesIDs, [100])
    }

    // 5. MyStuffView triggers refreshPinsIfStale on appear when authenticated.
    func testMyStuffViewOnAppearRefreshesStalePinsWhenAuthenticated() async throws {
        var clock = Date(timeIntervalSince1970: 1_800_000_000)
        var loadCalls = 0
        var serverPins = PinsResponse(events: [10], futures: [])

        let manager = PinManager(
            defaults: defaults,
            serverLoad: {
                loadCalls += 1
                return serverPins
            },
            serverSync: { _, _, _ in },
            gameAlertsConfig: .live,
            now: { clock }
        )
        bind(manager, "user-mystuff")
        await manager.loadPins()
        XCTAssertEqual(loadCalls, 1)

        serverPins = PinsResponse(events: [10, 25], futures: [250])
        clock = clock.addingTimeInterval(PinManager.crossDeviceRefreshMinInterval + 2)

        let auth = AuthManager()
        auth.setAuthenticatedUserForTest14562(
            AuthUser(id: 901, email: "maya@example.com", displayName: "Maya", photoUrl: nil, onboardingCompleted: true, createdAt: nil),
            accessLevel: nil
        )
        let nav = NavigationCoordinator()
        let view = MyStuffView()
            .environmentObject(auth)
            .environmentObject(nav)
            .environmentObject(manager)
        let host = hostForMeasurement(view, at: .large)
        let scene = UIApplication.shared.connectedScenes.compactMap { $0 as? UIWindowScene }.first
        let bounds = CGRect(x: 0, y: 0, width: 390, height: 844)
        let window = scene.map { UIWindow(windowScene: $0) } ?? UIWindow(frame: bounds)
        window.frame = bounds
        window.rootViewController = host
        window.makeKeyAndVisible()
        defer {
            window.isHidden = true
            window.rootViewController = nil
        }

        let deadline = Date().addingTimeInterval(3.0)
        while Date() < deadline && loadCalls < 2 {
            host.view.setNeedsLayout()
            host.view.layoutIfNeeded()
            try? await Task.sleep(for: .milliseconds(30))
        }
        XCTAssertEqual(loadCalls, 2, "MyStuffView onAppear must trigger stale cross-device pin refresh when authenticated")
        XCTAssertEqual(manager.orderedEventIDs, [10, 25])
        XCTAssertEqual(manager.orderedFuturesIDs, [250])
    }
}
