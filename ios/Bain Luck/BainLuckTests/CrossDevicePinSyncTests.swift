import Combine
import SwiftUI
import UIKit
import Vision
import XCTest
@testable import Bain_Luck

private final class EmptyMyStuffFeedProviderPinSync: MyStuffFeedProviding, @unchecked Sendable {
    nonisolated func fetchMyTeamsFeed() async throws -> FeedResponse {
        try await fetchMyTeamsFeed(bypassCache: false)
    }

    nonisolated func fetchMyTeamsFeed(bypassCache: Bool) async throws -> FeedResponse {
        _ = bypassCache
        return try JSONDecoder.pinSyncSnakeCase.decode(
            FeedResponse.self,
            from: Data(#"{"items":[],"total":0,"limit":12,"offset":0,"has_more":false}"#.utf8)
        )
    }

    nonisolated func fetchMyTeamFuturesSection(limit: Int) async throws -> TeamFuturesResponse {
        _ = limit
        return TeamFuturesResponse(items: [], teamIds: [], totalCount: 0)
    }
}

private extension JSONDecoder {
    nonisolated static var pinSyncSnakeCase: JSONDecoder {
        let dec = JSONDecoder()
        dec.keyDecodingStrategy = .convertFromSnakeCase
        return dec
    }
}

@MainActor
private final class PinSyncScenePhaseDriver: ObservableObject {
    @Published var phase: ScenePhase = .active
}

private struct PinSyncHostedMyStuffView: View {
    @ObservedObject var driver: PinSyncScenePhaseDriver
    let landingVM: MyStuffLandingViewModel295A
    let pinContent: SavedPinContentViewModel
    let feedVM: MyStuffViewModel

    var body: some View {
        MyStuffView(
            landingVMForTest: landingVM,
            pinContentForTest: pinContent,
            feedVMForTest: feedVM
        )
        .environment(\.scenePhase, driver.phase)
    }
}

private final class PinSyncAsyncGate: @unchecked Sendable {
    private let lock = NSLock()
    private var opened = false
    private var continuations: [CheckedContinuation<Void, Never>] = []
    private var enteredContinuations: [CheckedContinuation<Void, Never>] = []
    private var enteredCount = 0

    func wait() async {
        let enteredPending: [CheckedContinuation<Void, Never>] = lock.withLock {
            enteredCount += 1
            let pending = enteredContinuations
            enteredContinuations.removeAll()
            return pending
        }
        for cont in enteredPending { cont.resume() }

        await withCheckedContinuation { cont in
            lock.lock()
            if opened {
                lock.unlock()
                cont.resume()
                return
            }
            continuations.append(cont)
            lock.unlock()
        }
    }

    func waitUntilEntered(minCount: Int = 1) async {
        let alreadyReached = lock.withLock { enteredCount >= minCount }
        if alreadyReached { return }
        while lock.withLock({ enteredCount < minCount }) {
            await withCheckedContinuation { cont in
                lock.lock()
                if enteredCount >= minCount {
                    lock.unlock()
                    cont.resume()
                    return
                }
                enteredContinuations.append(cont)
                lock.unlock()
            }
        }
    }

    func open() {
        let pending: [CheckedContinuation<Void, Never>] = lock.withLock {
            opened = true
            let list = continuations
            continuations.removeAll()
            return list
        }
        for cont in pending { cont.resume() }
    }
}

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

    // 6. Concurrent callers coalesce onto one in-flight serverLoad; auth switch mid-wait returns false.
    func testCoalescingConcurrentRefreshAndAuthReset() async {
        var clock = Date(timeIntervalSince1970: 1_800_000_000)
        var loadCalls = 0
        var serverPins = PinsResponse(events: [10], futures: [])
        let gate = PinSyncAsyncGate()
        var gateNextLoad = false

        let manager = PinManager(
            defaults: defaults,
            serverLoad: {
                loadCalls += 1
                if gateNextLoad {
                    gateNextLoad = false
                    await gate.wait()
                }
                return serverPins
            },
            serverSync: { _, _, _ in },
            gameAlertsConfig: .live,
            now: { clock }
        )
        bind(manager, "user-coalesce")
        await manager.loadPins()
        XCTAssertEqual(loadCalls, 1)

        serverPins = PinsResponse(events: [10, 42], futures: [420])
        clock = clock.addingTimeInterval(PinManager.crossDeviceRefreshMinInterval + 1)
        gateNextLoad = true

        let appCaller = Task { await manager.refreshPinsIfStale() }
        await gate.waitUntilEntered()
        let viewCaller = Task { await manager.refreshPinsIfStale() }
        let pullCaller = Task { await manager.refreshPinsIfStale(force: true) }
        try? await Task.sleep(for: .milliseconds(20))
        XCTAssertEqual(loadCalls, 2, "Concurrent callers must share one serverLoad request")

        gate.open()
        let r1 = await appCaller.value
        let r2 = await viewCaller.value
        let r3 = await pullCaller.value
        XCTAssertTrue(r1 && r2 && r3, "All coalesced callers must receive true once pins update")
        XCTAssertEqual(manager.orderedEventIDs, [10, 42])
        XCTAssertEqual(manager.orderedFuturesIDs, [420])

        // Mid-flight account switch must return false to waiting callers and discard stale pins.
        let switchGate = PinSyncAsyncGate()
        var switchServerPins = PinsResponse(events: [999], futures: [])
        var switchGateArmed = false
        var switchLoadCalls = 0
        let switchManager = PinManager(
            defaults: defaults,
            serverLoad: {
                switchLoadCalls += 1
                if switchGateArmed {
                    switchGateArmed = false
                    await switchGate.wait()
                }
                return switchServerPins
            },
            serverSync: { _, _, _ in },
            gameAlertsConfig: .live,
            now: { clock }
        )
        bind(switchManager, "account-a")
        await switchManager.loadPins()
        switchServerPins = PinsResponse(events: [777], futures: [])
        clock = clock.addingTimeInterval(PinManager.crossDeviceRefreshMinInterval + 1)
        switchGateArmed = true

        let staleCaller = Task { await switchManager.refreshPinsIfStale() }
        await switchGate.waitUntilEntered()
        let waiterCaller = Task { await switchManager.refreshPinsIfStale() }
        try? await Task.sleep(for: .milliseconds(20))
        XCTAssertEqual(switchLoadCalls, 2, "waiterCaller must coalesce onto staleCaller before account switch")
        bind(switchManager, "account-b")
        switchGate.open()
        let s1 = await staleCaller.value
        let s2 = await waiterCaller.value
        XCTAssertFalse(s1)
        XCTAssertFalse(s2)
        XCTAssertFalse(switchManager.pinnedEventIDs.contains(777))
    }

    // 7. Full 54-case state matrix exercising real MyStuffView + MyStuffLandingViewModel295A + SavedPinContentViewModel:
    //    {event, future} x {0, 1, 3 existing pins} x {appFirstHeldOpen, viewFirst, alreadyOnMyStuffForeground} x {remoteAddition, remoteRemoval, localInFlightToggleWins}
    func testMyStuffExplicitReturnMatrixAll54Cases() async throws {
        enum PinKindCase: String, CaseIterable { case event, future }
        enum RaceOrderCase: String, CaseIterable { case appFirstHeldOpen, viewFirst, alreadyOnMyStuffForeground }
        enum MutationCase: String, CaseIterable { case remoteAddition, remoteRemoval, localInFlightToggleWins }

        let emptyDiscover = try JSONDecoder.pinSyncSnakeCase.decode(
            FeedResponse.self,
            from: Data(#"{"items":[],"total":0,"limit":12,"offset":0,"has_more":false}"#.utf8)
        )
        let scene = UIApplication.shared.connectedScenes.compactMap { $0 as? UIWindowScene }.first
        let bounds = CGRect(x: 0, y: 0, width: 390, height: 844)
        let window = scene.map { UIWindow(windowScene: $0) } ?? UIWindow(frame: bounds)
        window.frame = bounds
        window.makeKeyAndVisible()
        defer {
            window.isHidden = true
            window.rootViewController = nil
        }

        var caseCount = 0
        for kind in PinKindCase.allCases {
            for existingCount in [0, 1, 3] {
                for order in RaceOrderCase.allCases {
                    for mutation in MutationCase.allCases {
                        caseCount += 1
                        let label = "\(kind.rawValue)/existing=\(existingCount)/\(order.rawValue)/\(mutation.rawValue)"
                        let caseSuite = "CrossDevicePinSync.Matrix.\(caseCount).\(UUID().uuidString)"
                        let caseDefaults = UserDefaults(suiteName: caseSuite)!
                        defer { caseDefaults.removePersistentDomain(forName: caseSuite) }

                        let existingIDs: [Int] = (0..<existingCount).map { idx in
                            (kind == .event ? 5000 : 8000) + idx
                        }
                        let remoteAddID = kind == .event ? 5100 : 8100
                        let localToggleID = kind == .event ? 5200 : 8200

                        let initialEvents = kind == .event ? existingIDs : []
                        let initialFutures = kind == .future ? existingIDs : []

                        var nextEvents = initialEvents
                        var nextFutures = initialFutures
                        switch mutation {
                        case .remoteAddition, .localInFlightToggleWins:
                            if kind == .event { nextEvents.append(remoteAddID) }
                            else { nextFutures.append(remoteAddID) }
                        case .remoteRemoval:
                            if existingCount > 0 {
                                if kind == .event { nextEvents.removeFirst() }
                                else { nextFutures.removeFirst() }
                            }
                        }

                        var clock = Date(timeIntervalSince1970: 1_800_000_000)
                        var loadCalls = 0
                        var serverPins = PinsResponse(events: initialEvents, futures: initialFutures)
                        var armLoadGate = false
                        let loadGate = PinSyncAsyncGate()
                        let syncGate = PinSyncAsyncGate()

                        let manager = PinManager(
                            defaults: caseDefaults,
                            serverLoad: {
                                loadCalls += 1
                                if armLoadGate {
                                    armLoadGate = false
                                    await loadGate.wait()
                                }
                                return serverPins
                            },
                            serverSync: { _, _, _ in
                                await syncGate.wait()
                            },
                            gameAlertsConfig: .live,
                            now: { clock }
                        )
                        bind(manager, "matrix-user-\(caseCount)")
                        await manager.loadPins()
                        XCTAssertEqual(loadCalls, 1, label)

                        let pinContent = SavedPinContentViewModel { pin in
                            try! Self.makeSyntheticPinContent(pin)
                        }
                        let landingVM = MyStuffLandingViewModel295A(
                            defaults: caseDefaults,
                            singleSubjectHydrator: { _ in .init() },
                            discoverFetcher: { emptyDiscover },
                            nowProvider: { clock },
                            coldOpenSettleWindow: 0.01
                        )
                        let feedVM = MyStuffViewModel(
                            client: EmptyMyStuffFeedProviderPinSync(),
                            telemetry: nil,
                            autoRefreshEnabled: false
                        )
                        let auth = AuthManager(restoreOnInit: false)
                        auth.setAuthenticatedUserForTest14562(
                            AuthUser(id: 700 + caseCount, email: "player@example.com", displayName: "Player", photoUrl: nil, onboardingCompleted: true, createdAt: nil),
                            accessLevel: nil
                        )
                        let nav = NavigationCoordinator()
                        nav.selectedTab = .myStuff
                        let followManager = FollowManager295A(defaults: caseDefaults)
                        let checklistStore = FirstRunChecklistStore364A(defaults: caseDefaults)
                        checklistStore.dismissFromMyStuff()
                        let driver = PinSyncScenePhaseDriver()

                        let root = PinSyncHostedMyStuffView(
                            driver: driver,
                            landingVM: landingVM,
                            pinContent: pinContent,
                            feedVM: feedVM
                        )
                        .environmentObject(auth)
                        .environmentObject(nav)
                        .environmentObject(manager)
                        .environment(\.followManager295A, followManager)
                        .environment(\.firstRunChecklistStore364A, checklistStore)

                        let host = hostForMeasurement(root, at: .large)
                        window.rootViewController = host
                        try await waitForCondition(timeout: 2.0, host: host) {
                            landingVM.hasSettledInitialLoad && landingVM.committedPinnedPins == manager.savedPins
                        }
                        XCTAssertEqual(landingVM.committedPinnedPins, manager.savedPins, "Initial commit mismatch: \(label)")

                        // Switch away (except alreadyOnMyStuffForeground), background >=16s, change server pins.
                        if order != .alreadyOnMyStuffForeground {
                            nav.selectedTab = .discover
                            host.view.setNeedsLayout()
                            host.view.layoutIfNeeded()
                            try? await Task.sleep(for: .milliseconds(10))
                        }
                        driver.phase = .background
                        host.view.setNeedsLayout()
                        host.view.layoutIfNeeded()
                        try? await Task.sleep(for: .milliseconds(10))

                        clock = clock.addingTimeInterval(PinManager.crossDeviceRefreshMinInterval + 1)
                        serverPins = PinsResponse(events: nextEvents, futures: nextFutures)
                        armLoadGate = true
                        let preReturnLoads = loadCalls

                        var appTask: Task<Bool, Never>?
                        switch order {
                        case .appFirstHeldOpen:
                            appTask = Task { await manager.refreshPinsIfStale() }
                            await loadGate.waitUntilEntered()
                            nav.selectedTab = .myStuff
                            driver.phase = .active
                        case .viewFirst:
                            nav.selectedTab = .myStuff
                            driver.phase = .active
                            await loadGate.waitUntilEntered()
                            appTask = Task { await manager.refreshPinsIfStale() }
                        case .alreadyOnMyStuffForeground:
                            appTask = Task { await manager.refreshPinsIfStale() }
                            await loadGate.waitUntilEntered()
                            driver.phase = .active
                        }

                        var localTask: Task<Void, Never>?
                        if mutation == .localInFlightToggleWins {
                            // Local pin toggles mid-read while serverLoad is held open.
                            localTask = manager.togglePin(type: kind.rawValue, id: localToggleID)
                        }

                        host.view.setNeedsLayout()
                        host.view.layoutIfNeeded()
                        try? await Task.sleep(for: .milliseconds(15))

                        // Release the held foreground read; let both reads and pinContent settle.
                        loadGate.open()
                        let appDidRefresh = await appTask?.value ?? false
                        XCTAssertTrue(appDidRefresh, "Coalesced refresh must succeed: \(label)")
                        XCTAssertEqual(loadCalls, preReturnLoads + 1, "App + view must coalesce to one serverLoad: \(label)")

                        var expectedIDs: [Int] = kind == .event ? nextEvents : nextFutures
                        if mutation == .localInFlightToggleWins {
                            expectedIDs.append(localToggleID)
                        }
                        let expectedPins = expectedIDs.map { SavedPin(type: kind.rawValue, value: $0) }

                        try await waitForCondition(timeout: 2.5, host: host) {
                            let committed = landingVM.committedPinnedPins ?? []
                            let section = SavedPinContent.section(pins: committed, feed: feedVM.items, content: pinContent.content)
                            return manager.savedPins == expectedPins
                                && committed == expectedPins
                                && Set(pinContent.content.keys) == Set(expectedPins)
                                && section.fallbacks.isEmpty
                                && Self.sectionIDs(section.items) == expectedPins.map(\.id)
                        }

                        let finalCommitted = landingVM.committedPinnedPins ?? []
                        let finalSection = SavedPinContent.section(pins: finalCommitted, feed: feedVM.items, content: pinContent.content)
                        XCTAssertEqual(manager.savedPins, expectedPins, "manager.savedPins mismatch: \(label)")
                        XCTAssertEqual(finalCommitted, expectedPins, "committedPinnedPins mismatch: \(label)")
                        XCTAssertEqual(Set(pinContent.content.keys), Set(expectedPins), "pinContent keys mismatch: \(label)")
                        XCTAssertTrue(finalSection.fallbacks.isEmpty, "Unexpected fallbacks in \(label)")
                        XCTAssertEqual(Self.sectionIDs(finalSection.items), expectedPins.map(\.id), "Rendered Pinned rows mismatch: \(label)")

                        syncGate.open()
                        await localTask?.value
                        window.rootViewController = nil
                    }
                }
            }
        }
        XCTAssertEqual(caseCount, 54)
    }

    // 8. Visual OCR check: after app-first foreground read held open while returning to My Stuff,
    //    both a newly pinned event and a newly pinned futures market appear inside the rendered Pinned section.
    func testAppFirstExplicitReturnRendersRemoteEventAndFutureViaOCR() async throws {
        var clock = Date(timeIntervalSince1970: 1_800_000_000)
        var serverPins = PinsResponse(events: [9101], futures: [])
        var armGate = false
        let loadGate = PinSyncAsyncGate()
        let emptyDiscover = try JSONDecoder.pinSyncSnakeCase.decode(
            FeedResponse.self,
            from: Data(#"{"items":[],"total":0,"limit":12,"offset":0,"has_more":false}"#.utf8)
        )

        let manager = PinManager(
            defaults: defaults,
            serverLoad: {
                if armGate {
                    armGate = false
                    await loadGate.wait()
                }
                return serverPins
            },
            serverSync: { _, _, _ in },
            gameAlertsConfig: .live,
            now: { clock }
        )
        bind(manager, "user-ocr-return")
        await manager.loadPins()

        let pinContent = SavedPinContentViewModel { pin in
            if pin.value == 9102 {
                return .event(FeedEventData(savedPinDetail: try! Self.makeEventDetail(id: 9102, away: "Denver Nuggets", home: "Boston Celtics")))
            }
            if pin.value == 9202 {
                return .market(FeedFuturesData(savedPinDetail: try! Self.makeMarketDetail(id: 9202, name: "NBA Championship 2027")))
            }
            return try! Self.makeSyntheticPinContent(pin)
        }
        let landingVM = MyStuffLandingViewModel295A(
            defaults: defaults,
            singleSubjectHydrator: { _ in .init() },
            discoverFetcher: { emptyDiscover },
            nowProvider: { clock },
            coldOpenSettleWindow: 0.01
        )
        let feedVM = MyStuffViewModel(
            client: EmptyMyStuffFeedProviderPinSync(),
            telemetry: nil,
            autoRefreshEnabled: false
        )
        let auth = AuthManager(restoreOnInit: false)
        auth.setAuthenticatedUserForTest14562(
            AuthUser(id: 999, email: "reader@example.com", displayName: "Reader", photoUrl: nil, onboardingCompleted: true, createdAt: nil),
            accessLevel: nil
        )
        let nav = NavigationCoordinator()
        nav.selectedTab = .myStuff
        let followManager = FollowManager295A(defaults: defaults)
        let checklistStore = FirstRunChecklistStore364A(defaults: defaults)
        checklistStore.dismissFromMyStuff()
        let driver = PinSyncScenePhaseDriver()

        let root = PinSyncHostedMyStuffView(
            driver: driver,
            landingVM: landingVM,
            pinContent: pinContent,
            feedVM: feedVM
        )
        .environmentObject(auth)
        .environmentObject(nav)
        .environmentObject(manager)
        .environment(\.followManager295A, followManager)
        .environment(\.firstRunChecklistStore364A, checklistStore)

        let host = hostForMeasurement(root, at: .large)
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

        try await waitForCondition(timeout: 2.0, host: host) {
            landingVM.hasSettledInitialLoad && landingVM.committedPinnedPins == [SavedPin(type: "event", value: 9101)]
        }

        // Switch away, background 16s, pin new event 9102 + future 9202 on second device.
        nav.selectedTab = .discover
        driver.phase = .background
        try? await Task.sleep(for: .milliseconds(15))
        clock = clock.addingTimeInterval(PinManager.crossDeviceRefreshMinInterval + 1)
        serverPins = PinsResponse(events: [9101, 9102], futures: [9202])
        armGate = true

        // App-first foreground read held open while user returns to My Stuff.
        let appTask = Task { await manager.refreshPinsIfStale() }
        await loadGate.waitUntilEntered()
        nav.selectedTab = .myStuff
        driver.phase = .active
        try? await Task.sleep(for: .milliseconds(15))
        loadGate.open()
        let appRefreshed = await appTask.value
        XCTAssertTrue(appRefreshed)

        let expectedPins = [
            SavedPin(type: "event", value: 9101),
            SavedPin(type: "event", value: 9102),
            SavedPin(type: "future", value: 9202),
        ]
        try await waitForCondition(timeout: 2.5, host: host) {
            landingVM.committedPinnedPins == expectedPins && Set(pinContent.content.keys) == Set(expectedPins)
        }
        for _ in 0..<5 {
            host.view.setNeedsLayout()
            host.view.layoutIfNeeded()
            try? await Task.sleep(for: .milliseconds(25))
        }

        let renderer = UIGraphicsImageRenderer(bounds: bounds)
        let snapshot = renderer.image { _ in
            host.view.drawHierarchy(in: bounds, afterScreenUpdates: true)
        }
        let lines = try recognizeTextLines(in: snapshot)
        XCTAssertTrue(lines.contains { $0.contains("Pinned") }, "Expected Pinned header in \(lines)")
        XCTAssertTrue(lines.contains { $0.contains("Celtics") || $0.contains("Nuggets") }, "Expected newly pinned event row in \(lines)")
        XCTAssertTrue(lines.contains { $0.contains("NBA Championship") }, "Expected newly pinned futures row in \(lines)")
    }

    // MARK: - Helpers

    private func waitForCondition(
        timeout: TimeInterval,
        host: UIViewController,
        _ predicate: @MainActor () -> Bool
    ) async throws {
        let deadline = Date().addingTimeInterval(timeout)
        while Date() < deadline {
            host.view.setNeedsLayout()
            host.view.layoutIfNeeded()
            if predicate() { return }
            try? await Task.sleep(for: .milliseconds(15))
        }
    }

    private static func sectionIDs(_ items: [FeedItem]) -> [String] {
        items.compactMap { item in
            if let event = item.event { return "event:\(event.id)" }
            if let future = item.futures { return "future:\(future.id)" }
            return nil
        }
    }

    private static func makeSyntheticPinContent(_ pin: SavedPin) throws -> SavedPinContent {
        if pin.type == "event" {
            return .event(FeedEventData(savedPinDetail: try makeEventDetail(id: pin.value, away: "Away \(pin.value)", home: "Home \(pin.value)")))
        }
        return .market(FeedFuturesData(savedPinDetail: try makeMarketDetail(id: pin.value, name: "Market \(pin.value)")))
    }

    private static func makeEventDetail(id: Int, away: String, home: String) throws -> EventDetail {
        try JSONDecoder.pinSyncSnakeCase.decode(EventDetail.self, from: Data("""
        {
          "id": \(id),
          "sport": "basketball_nba",
          "home_team": "\(home)",
          "away_team": "\(away)",
          "commence_time": "2027-01-10T02:00:00Z",
          "status": "scheduled",
          "current_odds": {"home_probability": 0.61, "away_probability": 0.39}
        }
        """.utf8))
    }

    private static func makeMarketDetail(id: Int, name: String) throws -> FuturesMarketDetail {
        try JSONDecoder.pinSyncSnakeCase.decode(FuturesMarketDetail.self, from: Data("""
        {
          "id": \(id),
          "name": "\(name)",
          "sport": "basketball_nba",
          "sport_name": "NBA",
          "status": "open",
          "outcome_count": 2,
          "outcomes": [
            {"id": 1, "name": "Option A", "probability": 0.60, "rendered_percent": 60},
            {"id": 2, "name": "Option B", "probability": 0.40, "rendered_percent": 40}
          ]
        }
        """.utf8))
    }

    private func recognizeTextLines(in image: UIImage) throws -> [String] {
        guard let cgImage = image.cgImage else { return [] }
        let request = VNRecognizeTextRequest()
        request.recognitionLevel = .accurate
        request.recognitionLanguages = ["en-US"]
        let handler = VNImageRequestHandler(cgImage: cgImage, options: [:])
        try handler.perform([request])
        return (request.results ?? []).compactMap { $0.topCandidates(1).first?.string }
    }
}
