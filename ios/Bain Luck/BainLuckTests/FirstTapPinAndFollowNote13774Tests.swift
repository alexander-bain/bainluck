import Combine
import Darwin
import SwiftUI
import UIKit
import XCTest
@testable import Bain_Luck

@MainActor
final class FirstTapPinAndFollowNote13774Tests: XCTestCase {

    override class func setUp() {
        super.setUp()
        setAutomation(true)
    }

    override class func tearDown() {
        setAutomation(false)
        super.tearDown()
    }

    private static func setAutomation(_ enabled: Bool) {
        guard let lib = dlopen("/usr/lib/libAccessibility.dylib", RTLD_NOW),
              let symbol = dlsym(lib, "_AXSSetAutomationEnabled") else { return }
        typealias SetEnabled = @convention(c) (Int32) -> Void
        unsafeBitCast(symbol, to: SetEnabled.self)(enabled ? 1 : 0)
    }

    // MARK: - Store & Persistence Contract (#13774 · Decision 712: A · Decision 720: A)

    func testPinAndFollowFirstTapNotesShowOncePerPersonAndOncePerGuestDevice() {
        let suite = "FirstTapPinAndFollowNote13774Tests.\(UUID().uuidString)"
        guard let defaults = UserDefaults(suiteName: suite) else {
            return XCTFail("Failed to allocate isolated UserDefaults")
        }
        defer { defaults.removePersistentDomain(forName: suite) }

        let store = FirstTapActionNoteStore13774(defaults: defaults)

        XCTAssertEqual(FirstTapActionNoteStore13774.pinMessage, "Pinned: it stays at the top of My Stuff.")
        XCTAssertEqual(FirstTapActionNoteStore13774.productionFollowMessage, "Following: always in My Stuff from now on.")

        // Guest device sees Pin once and Follow once, independently.
        XCTAssertEqual(
            store.consumeIfEligible(kind: .pin, userID: nil, isAuthenticated: false),
            "Pinned: it stays at the top of My Stuff."
        )
        XCTAssertNil(store.consumeIfEligible(kind: .pin, userID: nil, isAuthenticated: false))

        XCTAssertEqual(
            store.consumeIfEligible(kind: .follow, userID: nil, isAuthenticated: false),
            "Following: always in My Stuff from now on."
        )
        XCTAssertNil(store.consumeIfEligible(kind: .follow, userID: nil, isAuthenticated: false))

        // Signed-in User A gets each note once; User B gets each note once.
        XCTAssertEqual(
            store.consumeIfEligible(kind: .pin, userID: "user-a", isAuthenticated: true),
            "Pinned: it stays at the top of My Stuff."
        )
        XCTAssertNil(store.consumeIfEligible(kind: .pin, userID: "user-a", isAuthenticated: true))
        XCTAssertEqual(
            store.consumeIfEligible(kind: .pin, userID: "user-b", isAuthenticated: true),
            "Pinned: it stays at the top of My Stuff."
        )

        XCTAssertEqual(
            store.consumeIfEligible(kind: .follow, userID: "user-a", isAuthenticated: true),
            "Following: always in My Stuff from now on."
        )
        XCTAssertNil(store.consumeIfEligible(kind: .follow, userID: "user-a", isAuthenticated: true))
        XCTAssertEqual(
            store.consumeIfEligible(kind: .follow, userID: "user-b", isAuthenticated: true),
            "Following: always in My Stuff from now on."
        )
        XCTAssertNil(store.consumeIfEligible(kind: .follow, userID: "user-b", isAuthenticated: true))
    }

    func testFollowPersistsTeamLeagueSetAndSubjectAcrossRelaunchesSignedOutAndSignedIn() {
        let suite = "FirstTapPinAndFollowNote13774Tests.Persist.\(UUID().uuidString)"
        guard let defaults = UserDefaults(suiteName: suite) else {
            return XCTFail("Failed to allocate isolated UserDefaults")
        }
        defer { defaults.removePersistentDomain(forName: suite) }

        let team = FollowedSubject295A.team(slug: "northbridge-rovers", teamId: 401, name: "Northbridge Rovers", sportKey: "soccer")
        let league = FollowedSubject295A.league(slug: "nba", sportKey: "basketball_nba", name: "NBA")
        let setSubject = FollowedSubject295A.set(slug: "winter-finals", setKind: .tournament, name: "Winter Finals")
        let topicSubject = FollowedSubject295A.subject(slug: "civic-transit", name: "Civic Transit")

        let manager1 = FollowManager295A(defaults: defaults, initialSubjects: [])
        manager1.setAuthenticated(false, userID: nil)
        XCTAssertTrue(manager1.toggle(team))
        XCTAssertTrue(manager1.toggle(league))
        XCTAssertTrue(manager1.toggle(setSubject))
        XCTAssertTrue(manager1.toggle(topicSubject))

        // Relaunch signed out -> all four remain followed for My Stuff
        let relaunchedGuest = FollowManager295A(defaults: defaults)
        relaunchedGuest.setAuthenticated(false, userID: nil)
        XCTAssertTrue(relaunchedGuest.isFollowing(team))
        XCTAssertTrue(relaunchedGuest.isFollowing(league))
        XCTAssertTrue(relaunchedGuest.isFollowing(setSubject))
        XCTAssertTrue(relaunchedGuest.isFollowing(topicSubject))
        XCTAssertTrue(relaunchedGuest.subjects.allSatisfy(FollowSupportPolicy14244.isSupportedForMyStuff))

        // Relaunch signed in -> all four stay followed for My Stuff
        let relaunchedSignedIn = FollowManager295A(defaults: defaults)
        relaunchedSignedIn.setAuthenticated(true, userID: "reader-relaunch")
        XCTAssertTrue(relaunchedSignedIn.isFollowing(team))
        XCTAssertTrue(relaunchedSignedIn.isFollowing(league))
        XCTAssertTrue(relaunchedSignedIn.isFollowing(setSubject))
        XCTAssertTrue(relaunchedSignedIn.isFollowing(topicSubject))
    }

    func testUnpinAndPinLimitRefusalNeverConsumeOrShowFirstTapNote() {
        let suite = "FirstTapPinAndFollowNote13774Tests.Limit.\(UUID().uuidString)"
        guard let defaults = UserDefaults(suiteName: suite) else {
            return XCTFail("Failed to allocate isolated UserDefaults")
        }
        defer { defaults.removePersistentDomain(forName: suite) }

        let noteStore = FirstTapActionNoteStore13774(defaults: defaults)
        let pinManager = PinManager(
            defaults: defaults,
            allowLegacyGuestPins: false,
            initialBinding: PinAccountBinding(userID: nil, authenticated: false)
        )
        for idx in 1...PinManager.maxPinsPerType {
            pinManager.togglePin(type: "future", id: idx)
        }
        XCTAssertEqual(pinManager.pinnedFuturesIDs.count, PinManager.maxPinsPerType)
        noteStore.dismissBanner()
        defaults.removeObject(forKey: "bainluck.firstTapNote13774.v1.guest.pin")
        XCTAssertFalse(noteStore.hasShown(kind: .pin, userID: nil, isAuthenticated: false))

        let tapTrigger = PassthroughSubject<Void, Never>()
        let (window, host) = mountView(
            VStack(alignment: .leading, spacing: 12) {
                HStack(alignment: .top) {
                    Text("Will Northbridge Rovers win the cup?")
                        .font(.subheadline.weight(.semibold))
                    Spacer(minLength: 8)
                    PinButton(
                        type: "future",
                        id: 9999,
                        compact: true,
                        firstTapNoteStore: noteStore,
                        testTapPublisher13774: tapTrigger.eraseToAnyPublisher()
                    )
                }
                .padding(14)
                .background(Color.cardBackground, in: RoundedRectangle(cornerRadius: 12))
                Spacer(minLength: 0)
            }
            .overlay { FirstTapActionNoteToastHost13774(store: noteStore) }
            .padding(16)
            .environmentObject(pinManager),
            width: 390,
            height: 360,
            dynamicType: .large
        )
        defer {
            window.isHidden = true
            window.rootViewController = nil
        }
        settle(host)

        // At limit: togglePin refuses to add market 9999 -> note stays unconsumed and hidden.
        tapTrigger.send(())
        settle(host)
        XCTAssertFalse(pinManager.isPinned(type: "future", id: 9999))
        XCTAssertNil(noteStore.activeBanner)
        XCTAssertFalse(noteStore.hasShown(kind: .pin, userID: nil, isAuthenticated: false))

        // Unpin market 1 -> unpin must NOT consume or show first-tap Pin note.
        pinManager.togglePin(type: "future", id: 1)
        XCTAssertNil(noteStore.activeBanner)
        XCTAssertFalse(noteStore.hasShown(kind: .pin, userID: nil, isAuthenticated: false))
    }

    // MARK: - Non-overlapping Above-Tab-Bar Placement + Zero Layout Shift + 390pt Renders (#13774)

    func testPinButtonFirstTapShowsNoteAboveTabBarWithoutCoveringCardOrShiftingLayout() async throws {
        let suite = "FirstTapPinAndFollowNote13774Tests.RenderPin.\(UUID().uuidString)"
        guard let defaults = UserDefaults(suiteName: suite) else {
            return XCTFail("Failed to allocate isolated UserDefaults")
        }
        defer { defaults.removePersistentDomain(forName: suite) }

        let noteStore = FirstTapActionNoteStore13774(defaults: defaults)
        let pinManager = PinManager(
            defaults: defaults,
            allowLegacyGuestPins: false,
            initialBinding: PinAccountBinding(userID: "reader-13774", authenticated: true),
            serverLoad: { PinsResponse(events: [], futures: []) },
            serverSync: { _, _, _ in }
        )
        await pinManager.loadPins()
        XCTAssertEqual(pinManager.loadState, .loaded)

        let tapFirst = PassthroughSubject<Void, Never>()
        let tapSecond = PassthroughSubject<Void, Never>()
        let frames = FrameRecorder13774()

        let harness = PinCardHarness13774(
            pinManager: pinManager,
            noteStore: noteStore,
            tapFirst: tapFirst.eraseToAnyPublisher(),
            tapSecond: tapSecond.eraseToAnyPublisher(),
            recorder: frames
        )

        let height: CGFloat = 664
        let (window, host) = mountView(harness, width: 390, height: height, dynamicType: .large)
        settle(host)

        let baselineCard1 = frames.frames["card1"]
        let baselineSibling = frames.frames["sibling"]
        XCTAssertNotNil(baselineCard1)
        XCTAssertNotNil(baselineSibling)
        XCTAssertNil(noteStore.activeBanner)

        // First tap on card 1 pins it, settles bookmark.fill, and shows note above tab bar without covering any element.
        tapFirst.send(())
        for _ in 0..<20 where pinManager.isSaving(type: "future", id: 901) {
            try await Task.sleep(for: .milliseconds(20))
        }
        settle(host)

        XCTAssertTrue(pinManager.isPinned(type: "future", id: 901))
        XCTAssertFalse(pinManager.isSaving(type: "future", id: 901))
        XCTAssertTrue(noteStore.hasShown(kind: .pin, userID: "reader-13774", isAuthenticated: true))
        XCTAssertEqual(noteStore.activeBanner?.message, "Pinned: it stays at the top of My Stuff.")
        XCTAssertEqual(frames.frames["card1"], baselineCard1)
        XCTAssertEqual(frames.frames["sibling"], baselineSibling)
        try assertBannerClearsCardAndTabBar(frames: frames, keys: ["card1", "card1Title", "card1Pct1", "card1Pct2", "card1Button", "sibling"], viewportHeight: height)

        try writeRenderPNG(captureHost(host, size: CGSize(width: 390, height: height)), fileName: "13774-pin-first-tap-390.png")
        window.isHidden = true
        window.rootViewController = nil

        // Second tap on card 2 stays quiet (note absent).
        noteStore.dismissBanner()
        let tapFirst2 = PassthroughSubject<Void, Never>()
        let tapSecond2 = PassthroughSubject<Void, Never>()
        let frames2 = FrameRecorder13774()
        let harness2 = PinCardHarness13774(
            pinManager: pinManager,
            noteStore: noteStore,
            tapFirst: tapFirst2.eraseToAnyPublisher(),
            tapSecond: tapSecond2.eraseToAnyPublisher(),
            recorder: frames2
        )
        let (window2, host2) = mountView(harness2, width: 390, height: height, dynamicType: .large)
        defer {
            window2.isHidden = true
            window2.rootViewController = nil
        }
        settle(host2)

        tapSecond2.send(())
        for _ in 0..<20 where pinManager.isSaving(type: "future", id: 902) {
            try await Task.sleep(for: .milliseconds(20))
        }
        settle(host2)

        XCTAssertTrue(pinManager.isPinned(type: "future", id: 902))
        XCTAssertNil(noteStore.activeBanner)
        XCTAssertFalse(DailyGameAXTreeCall227.strings(in: host2).contains("Pinned: it stays at the top of My Stuff."))

        try writeRenderPNG(captureHost(host2, size: CGSize(width: 390, height: height)), fileName: "13774-pin-second-tap-390.png")
    }

    func testPinButtonFirstTapRendersCleanlyAtAX5WithoutCoveringCardOrOverflow() async throws {
        let suite = "FirstTapPinAndFollowNote13774Tests.RenderPinAX5.\(UUID().uuidString)"
        guard let defaults = UserDefaults(suiteName: suite) else {
            return XCTFail("Failed to allocate isolated UserDefaults")
        }
        defer { defaults.removePersistentDomain(forName: suite) }

        let noteStore = FirstTapActionNoteStore13774(defaults: defaults)
        let pinManager = PinManager(
            defaults: defaults,
            allowLegacyGuestPins: false,
            initialBinding: PinAccountBinding(userID: "reader-ax5", authenticated: true),
            serverLoad: { PinsResponse(events: [], futures: []) },
            serverSync: { _, _, _ in }
        )
        await pinManager.loadPins()

        let tapFirst = PassthroughSubject<Void, Never>()
        let tapSecond = PassthroughSubject<Void, Never>()
        let frames = FrameRecorder13774()
        let harness = PinCardHarness13774(
            pinManager: pinManager,
            noteStore: noteStore,
            tapFirst: tapFirst.eraseToAnyPublisher(),
            tapSecond: tapSecond.eraseToAnyPublisher(),
            recorder: frames
        )

        let ax5Height: CGFloat = 960
        let (window, host) = mountView(harness, width: 390, height: ax5Height, dynamicType: .accessibility5)
        defer {
            window.isHidden = true
            window.rootViewController = nil
        }
        settle(host)

        let baselineCard1 = frames.frames["card1"]
        let baselineSibling = frames.frames["sibling"]

        tapFirst.send(())
        for _ in 0..<20 where pinManager.isSaving(type: "future", id: 901) {
            try await Task.sleep(for: .milliseconds(20))
        }
        settle(host)

        XCTAssertEqual(noteStore.activeBanner?.message, "Pinned: it stays at the top of My Stuff.")
        XCTAssertEqual(frames.frames["card1"], baselineCard1)
        XCTAssertEqual(frames.frames["sibling"], baselineSibling)
        try assertBannerClearsCardAndTabBar(frames: frames, keys: ["card1", "card1Title", "card1Pct1", "card1Pct2", "card1Button", "sibling"], viewportHeight: ax5Height)

        try writeRenderPNG(captureHost(host, size: CGSize(width: 390, height: ax5Height)), fileName: "13774-pin-first-tap-ax5-390.png")
    }

    func testFollowButtonProductionFirstTapShowsAboveTabBarDefaultAndAX5WithoutCoveringContent() throws {
        let suite = "FirstTapPinAndFollowNote13774Tests.Follow.\(UUID().uuidString)"
        guard let defaults = UserDefaults(suiteName: suite) else {
            return XCTFail("Failed to allocate isolated UserDefaults")
        }
        defer { defaults.removePersistentDomain(forName: suite) }

        let noteStore = FirstTapActionNoteStore13774(defaults: defaults)
        let followManager = FollowManager295A(defaults: defaults, initialSubjects: [])
        followManager.setAuthenticated(true, userID: "follow-reader-1")
        let alertsPrompt = GameAlertsPromptController295A(defaults: defaults, requestPermissionHandler: {})
        // Simulate reader who has already handled the Game Alerts ask so note shows immediately without waiting on sheet.
        defaults.set(true, forKey: GameAlertsPromptController295A.promptHandledPrefName)
        XCTAssertFalse(alertsPrompt.shouldOffer)

        let frames = FrameRecorder13774()
        let tapFirst = PassthroughSubject<Void, Never>()
        let tapSecond = PassthroughSubject<Void, Never>()
        let followView = FollowRowHarness13774(
            followManager: followManager,
            alertsPrompt: alertsPrompt,
            noteStore: noteStore,
            tapFirst: tapFirst.eraseToAnyPublisher(),
            tapSecond: tapSecond.eraseToAnyPublisher(),
            recorder: frames
        )

        let defaultHeight: CGFloat = 664
        let (window, host) = mountView(followView, width: 390, height: defaultHeight, dynamicType: .large)
        settle(host)

        let baseRow = frames.frames["followRow"]
        let baseSibling = frames.frames["followSibling"]

        tapFirst.send(())
        settle(host)
        XCTAssertTrue(noteStore.hasShown(kind: .follow, userID: "follow-reader-1", isAuthenticated: true))
        XCTAssertEqual(noteStore.activeBanner?.message, "Following: always in My Stuff from now on.")
        XCTAssertEqual(frames.frames["followRow"], baseRow)
        XCTAssertEqual(frames.frames["followSibling"], baseSibling)
        XCTAssertNil(host.presentedViewController, "First-tap Follow note is non-blocking, never a dialog")
        try assertBannerClearsCardAndTabBar(frames: frames, keys: ["followRow", "followTitle", "followButton", "followSibling"], viewportHeight: defaultHeight)

        try writeRenderPNG(captureHost(host, size: CGSize(width: 390, height: defaultHeight)), fileName: "13774-follow-first-tap-390.png")
        window.isHidden = true
        window.rootViewController = nil

        // Second person at AX5 renders cleanly above tab bar without covering row or next row
        noteStore.dismissBanner()
        let followManagerAX5 = FollowManager295A(defaults: defaults, initialSubjects: [])
        followManagerAX5.setAuthenticated(true, userID: "follow-reader-ax5")
        let framesAX5 = FrameRecorder13774()
        let tapAX5 = PassthroughSubject<Void, Never>()
        let tapAX5Second = PassthroughSubject<Void, Never>()
        let followAX5View = FollowRowHarness13774(
            followManager: followManagerAX5,
            alertsPrompt: alertsPrompt,
            noteStore: noteStore,
            tapFirst: tapAX5.eraseToAnyPublisher(),
            tapSecond: tapAX5Second.eraseToAnyPublisher(),
            recorder: framesAX5
        )
        let ax5Height: CGFloat = 844
        let (ax5Window, ax5Host) = mountView(followAX5View, width: 390, height: ax5Height, dynamicType: .accessibility5)
        defer {
            ax5Window.isHidden = true
            ax5Window.rootViewController = nil
        }
        settle(ax5Host)

        let baseAX5Row = framesAX5.frames["followRow"]
        let baseAX5Sibling = framesAX5.frames["followSibling"]
        tapAX5.send(())
        settle(ax5Host)

        XCTAssertEqual(noteStore.activeBanner?.message, "Following: always in My Stuff from now on.")
        XCTAssertEqual(framesAX5.frames["followRow"], baseAX5Row)
        XCTAssertEqual(framesAX5.frames["followSibling"], baseAX5Sibling)
        try assertBannerClearsCardAndTabBar(frames: framesAX5, keys: ["followRow", "followTitle", "followButton", "followSibling"], viewportHeight: ax5Height)

        try writeRenderPNG(captureHost(ax5Host, size: CGSize(width: 390, height: ax5Height)), fileName: "13774-follow-first-tap-ax5-390.png")
    }

    func testGameAlertsModalSheetDefersFirstTapPinAndFollowNotesUntilSheetDismisses() async throws {
        let suite = "FirstTapPinAndFollowNote13774Tests.AlertsSheet.\(UUID().uuidString)"
        guard let defaults = UserDefaults(suiteName: suite) else {
            return XCTFail("Failed to allocate isolated UserDefaults")
        }
        defer { defaults.removePersistentDomain(forName: suite) }

        let noteStore = FirstTapActionNoteStore13774(defaults: defaults)
        let alertsPrompt = GameAlertsPromptController295A(defaults: defaults, requestPermissionHandler: {})
        XCTAssertTrue(alertsPrompt.shouldOffer, "Precondition: alerts sheet will open on first Follow or event Pin")

        let followManager = FollowManager295A(defaults: defaults, initialSubjects: [])
        followManager.setAuthenticated(true, userID: "sheet-reader")
        let frames = FrameRecorder13774()
        let tapFollow = PassthroughSubject<Void, Never>()
        let tapFollowUnused = PassthroughSubject<Void, Never>()
        let followView = FollowRowHarness13774(
            followManager: followManager,
            alertsPrompt: alertsPrompt,
            noteStore: noteStore,
            tapFirst: tapFollow.eraseToAnyPublisher(),
            tapSecond: tapFollowUnused.eraseToAnyPublisher(),
            recorder: frames
        )
        let (window, host) = mountView(followView, width: 390, height: 664, dynamicType: .large)
        settle(host)

        // Tapping Follow when alerts sheet triggers: sheet opens, Follow note is NOT burned behind the modal!
        tapFollow.send(())
        settle(host)
        XCTAssertTrue(alertsPrompt.isSheetPresented)
        XCTAssertNil(noteStore.activeBanner)
        XCTAssertFalse(noteStore.hasShown(kind: .follow, userID: "sheet-reader", isAuthenticated: true))

        // Dismissing the alerts sheet now reveals the Follow note and marks it consumed.
        alertsPrompt.declineOffer()
        settle(host)
        XCTAssertFalse(alertsPrompt.isSheetPresented)
        XCTAssertTrue(noteStore.hasShown(kind: .follow, userID: "sheet-reader", isAuthenticated: true))
        XCTAssertEqual(noteStore.activeBanner?.message, "Following: always in My Stuff from now on.")
        window.isHidden = true
        window.rootViewController = nil

        // Same proof for first event Pin (game Pin raises the Game Alerts sheet on a fresh alerts prompt).
        noteStore.dismissBanner()
        let pinAlerts = GameAlertsPromptController295A(defaults: defaults, requestPermissionHandler: {})
        defaults.removeObject(forKey: GameAlertsPromptController295A.promptHandledPrefName)
        XCTAssertTrue(pinAlerts.shouldOffer)
        let pinManager = PinManager(
            defaults: defaults,
            allowLegacyGuestPins: false,
            initialBinding: PinAccountBinding(userID: "sheet-reader", authenticated: true),
            serverLoad: { PinsResponse(events: [], futures: []) },
            serverSync: { _, _, _ in }
        )
        await pinManager.loadPins()

        let tapEventPin = PassthroughSubject<Void, Never>()
        let (pinWindow, pinHost) = mountView(
            VStack {
                PinButton(
                    type: "event",
                    id: 7771,
                    compact: true,
                    firstTapNoteStore: noteStore,
                    testTapPublisher13774: tapEventPin.eraseToAnyPublisher()
                )
                Spacer(minLength: 0)
            }
            .overlay {
                PinFeedbackToast(firstTapNoteStore: noteStore)
            }
            .padding(24)
            .environmentObject(pinManager)
            .environment(\.gameAlertsPrompt295A, pinAlerts),
            width: 390,
            height: 664,
            dynamicType: .large
        )
        defer {
            pinWindow.isHidden = true
            pinWindow.rootViewController = nil
        }
        settle(pinHost)

        tapEventPin.send(())
        for _ in 0..<20 where pinManager.isSaving(type: "event", id: 7771) {
            try await Task.sleep(for: .milliseconds(20))
        }
        settle(pinHost)
        XCTAssertTrue(pinAlerts.isSheetPresented)
        XCTAssertNil(noteStore.activeBanner)
        XCTAssertFalse(noteStore.hasShown(kind: .pin, userID: "sheet-reader", isAuthenticated: true))

        pinAlerts.declineOffer()
        settle(pinHost)
        XCTAssertFalse(pinAlerts.isSheetPresented)
        XCTAssertTrue(noteStore.hasShown(kind: .pin, userID: "sheet-reader", isAuthenticated: true))
        XCTAssertEqual(noteStore.activeBanner?.message, "Pinned: it stays at the top of My Stuff.")
    }

    func testFirstTapNoteAnnouncesToVoiceOverWithExactSentenceOnlyWhenPresented() async throws {
        let suite = "FirstTapPinAndFollowNote13774Tests.VoiceOver.\(UUID().uuidString)"
        guard let defaults = UserDefaults(suiteName: suite) else {
            return XCTFail("Failed to allocate isolated UserDefaults")
        }
        defer { defaults.removePersistentDomain(forName: suite) }

        var announced: [String] = []
        let noteStore = FirstTapActionNoteStore13774(
            defaults: defaults,
            announceVoiceOver: { announced.append($0) }
        )

        // 1. Store-level: first Pin announces once, repeat stays silent; first Follow announces once, empty override stays silent.
        XCTAssertTrue(noteStore.presentIfEligible(kind: .pin, userID: "vo-user", isAuthenticated: true))
        XCTAssertEqual(announced, ["Pinned: it stays at the top of My Stuff."])
        XCTAssertEqual(announced.last, noteStore.activeBanner?.message)

        XCTAssertFalse(noteStore.presentIfEligible(kind: .pin, userID: "vo-user", isAuthenticated: true))
        XCTAssertEqual(announced.count, 1)

        XCTAssertFalse(noteStore.presentIfEligible(kind: .follow, userID: "vo-user", isAuthenticated: true, followMessageOverride: ""))
        XCTAssertEqual(announced.count, 1)

        XCTAssertTrue(noteStore.presentIfEligible(kind: .follow, userID: "vo-user", isAuthenticated: true))
        XCTAssertEqual(announced, [
            "Pinned: it stays at the top of My Stuff.",
            "Following: always in My Stuff from now on.",
        ])
        XCTAssertEqual(announced.last, noteStore.activeBanner?.message)

        // 2. End-to-end deferred UI flow: silent while Game Alerts sheet is presented, announces exact sentence upon dismissal.
        announced.removeAll()
        let followManager = FollowManager295A(defaults: defaults, initialSubjects: [])
        followManager.setAuthenticated(true, userID: "vo-sheet-reader")
        let alertsPrompt = GameAlertsPromptController295A(defaults: defaults, requestPermissionHandler: {})
        defaults.removeObject(forKey: GameAlertsPromptController295A.promptHandledPrefName)
        XCTAssertTrue(alertsPrompt.shouldOffer)

        let tapFollow = PassthroughSubject<Void, Never>()
        let tapFollowUnused = PassthroughSubject<Void, Never>()
        let frames = FrameRecorder13774()
        let followView = FollowRowHarness13774(
            followManager: followManager,
            alertsPrompt: alertsPrompt,
            noteStore: noteStore,
            tapFirst: tapFollow.eraseToAnyPublisher(),
            tapSecond: tapFollowUnused.eraseToAnyPublisher(),
            recorder: frames
        )
        let (window, host) = mountView(followView, width: 390, height: 664, dynamicType: .large)
        settle(host)
        tapFollow.send(())
        settle(host)
        XCTAssertTrue(alertsPrompt.isSheetPresented)
        XCTAssertTrue(announced.isEmpty, "VoiceOver must stay silent while modal sheet defers the note")

        alertsPrompt.declineOffer()
        settle(host)
        XCTAssertEqual(announced, ["Following: always in My Stuff from now on."])
        window.isHidden = true
        window.rootViewController = nil

        // Game Alerts handled -> immediate first Pin announces exact Pin sentence once; unpin stays silent.
        noteStore.dismissBanner()
        let pinManager = PinManager(
            defaults: defaults,
            allowLegacyGuestPins: false,
            initialBinding: PinAccountBinding(userID: "vo-sheet-reader", authenticated: true),
            serverLoad: { PinsResponse(events: [], futures: []) },
            serverSync: { _, _, _ in }
        )
        await pinManager.loadPins()

        let tapPin = PassthroughSubject<Void, Never>()
        let (pinWindow, pinHost) = mountView(
            VStack {
                PinButton(
                    type: "event",
                    id: 7772,
                    compact: true,
                    firstTapNoteStore: noteStore,
                    testTapPublisher13774: tapPin.eraseToAnyPublisher()
                )
                Spacer(minLength: 0)
            }
            .overlay {
                PinFeedbackToast(firstTapNoteStore: noteStore)
            }
            .padding(24)
            .environmentObject(pinManager)
            .environment(\.gameAlertsPrompt295A, alertsPrompt),
            width: 390,
            height: 664,
            dynamicType: .large
        )
        defer {
            pinWindow.isHidden = true
            pinWindow.rootViewController = nil
        }
        settle(pinHost)

        tapPin.send(())
        for _ in 0..<20 where pinManager.isSaving(type: "event", id: 7772) {
            try await Task.sleep(for: .milliseconds(20))
        }
        settle(pinHost)
        XCTAssertEqual(announced, [
            "Following: always in My Stuff from now on.",
            "Pinned: it stays at the top of My Stuff.",
        ])
        XCTAssertEqual(noteStore.activeBanner?.message, "Pinned: it stays at the top of My Stuff.")

        // Second tap (unpin) must not re-announce.
        tapPin.send(())
        for _ in 0..<20 where pinManager.isSaving(type: "event", id: 7772) {
            try await Task.sleep(for: .milliseconds(20))
        }
        settle(pinHost)
        XCTAssertEqual(announced.count, 2)
    }

    // MARK: - Helpers

    private func assertBannerClearsCardAndTabBar(
        frames: FrameRecorder13774,
        keys: [String],
        viewportHeight: CGFloat,
        file: StaticString = #filePath,
        line: UInt = #line
    ) throws {
        let bannerRect = try XCTUnwrap(frames.frames["banner"], "Missing banner frame", file: file, line: line)
        XCTAssertGreaterThanOrEqual(bannerRect.minX, 0, file: file, line: line)
        XCTAssertLessThanOrEqual(bannerRect.maxX, 390, file: file, line: line)
        XCTAssertLessThanOrEqual(
            bannerRect.maxY,
            viewportHeight - PinFeedbackToast.bottomClearance(horizontalSizeClass: .compact) + 1,
            "Banner must stay above tab bar clearance",
            file: file,
            line: line
        )
        for key in keys {
            let elementRect = try XCTUnwrap(frames.frames[key], "Missing frame for \(key)", file: file, line: line)
            XCTAssertFalse(
                bannerRect.intersects(elementRect),
                "First-tap note banner \(bannerRect) must not cover \(key) \(elementRect)",
                file: file,
                line: line
            )
        }
    }

    private func mountView<V: View>(
        _ view: V,
        width: CGFloat,
        height: CGFloat,
        dynamicType: DynamicTypeSize
    ) -> (UIWindow, UIViewController) {
        let bounds = CGRect(x: 0, y: 0, width: width, height: height)
        let wrapped = view
            .frame(width: width, height: height, alignment: .top)
            .background(Color(.systemGroupedBackground))
            .environment(\.colorScheme, .light)
            .environment(\.horizontalSizeClass, .compact)
        let host = hostForMeasurement(wrapped, at: dynamicType)
        host.safeAreaRegions = []
        host.overrideUserInterfaceStyle = .light
        host.traitOverrides.horizontalSizeClass = .compact
        host.preferredContentSize = CGSize(width: width, height: height)

        let scene = UIApplication.shared.connectedScenes.compactMap { $0 as? UIWindowScene }.first
        let window: UIWindow = scene.map { UIWindow(windowScene: $0) } ?? UIWindow(frame: bounds)
        window.frame = bounds
        window.overrideUserInterfaceStyle = .light
        window.rootViewController = host
        window.isHidden = false
        window.makeKeyAndVisible()
        host.view.frame = bounds
        return (window, host)
    }

    private func settle(_ host: UIViewController) {
        for _ in 0..<8 {
            host.view.setNeedsLayout()
            host.view.layoutIfNeeded()
            RunLoop.current.run(until: Date().addingTimeInterval(0.03))
        }
    }

    private func captureHost(_ host: UIViewController, size: CGSize) -> UIImage {
        let fmt = UIGraphicsImageRendererFormat()
        fmt.scale = 2.0
        fmt.opaque = true
        return UIGraphicsImageRenderer(size: size, format: fmt).image { _ in
            _ = host.view.drawHierarchy(in: host.view.bounds, afterScreenUpdates: true)
        }
    }

    private func writeRenderPNG(_ image: UIImage, fileName: String) throws {
        guard let png = image.pngData() else {
            return XCTFail("Failed to encode PNG for \(fileName)")
        }
        let dir = URL(
            fileURLWithPath: "/Users/bain/.gemini/antigravity/brain/4c590449-f20c-4ff4-921d-f7e1343a4327/renders-13774",
            isDirectory: true
        )
        try FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)
        try png.write(to: dir.appendingPathComponent(fileName))
    }
}

private final class FrameRecorder13774 {
    var frames: [String: CGRect] = [:]
}

private struct FrameMapKey13774: PreferenceKey {
    static let defaultValue: [String: CGRect] = [:]
    static func reduce(value: inout [String: CGRect], nextValue: () -> [String: CGRect]) {
        value.merge(nextValue(), uniquingKeysWith: { _, new in new })
    }
}

private extension View {
    func recordFrame13774(_ key: String) -> some View {
        background(
            GeometryReader { geo in
                Color.clear.preference(key: FrameMapKey13774.self, value: [key: geo.frame(in: .global)])
            }
        )
    }
}

private struct PinCardHarness13774: View {
    @ObservedObject var pinManager: PinManager
    @ObservedObject var noteStore: FirstTapActionNoteStore13774
    let tapFirst: AnyPublisher<Void, Never>
    let tapSecond: AnyPublisher<Void, Never>
    let recorder: FrameRecorder13774

    var body: some View {
        ZStack(alignment: .bottom) {
            ScrollView {
                VStack(alignment: .leading, spacing: 12) {
                    Text("#13774 PIN NOTE")
                        .font(.caption2.weight(.bold))
                        .foregroundStyle(.secondary)
                        .fixedSize(horizontal: false, vertical: true)

                    VStack(alignment: .leading, spacing: 6) {
                        HStack(alignment: .top, spacing: 8) {
                            Text("Northbridge Cup")
                                .font(.subheadline.weight(.semibold))
                                .fixedSize(horizontal: false, vertical: true)
                                .recordFrame13774("card1Title")
                            Spacer(minLength: 4)
                            PinButton(
                                type: "future",
                                id: 901,
                                compact: true,
                                firstTapNoteStore: noteStore,
                                testTapPublisher13774: tapFirst
                            )
                            .recordFrame13774("card1Button")
                        }
                        HStack(spacing: 12) {
                            Text("Yes 64%")
                                .font(.subheadline.weight(.bold))
                                .foregroundStyle(.primary)
                                .recordFrame13774("card1Pct1")
                            Text("No 36%")
                                .font(.subheadline.weight(.semibold))
                                .foregroundStyle(.secondary)
                                .recordFrame13774("card1Pct2")
                        }
                    }
                    .padding(12)
                    .background(RoundedRectangle(cornerRadius: 14).fill(Color.cardBackground))
                    .recordFrame13774("card1")

                    VStack(alignment: .leading, spacing: 6) {
                        HStack(alignment: .top, spacing: 8) {
                            Text("Eastside Cup")
                                .font(.subheadline.weight(.semibold))
                                .fixedSize(horizontal: false, vertical: true)
                            Spacer(minLength: 4)
                            PinButton(
                                type: "future",
                                id: 902,
                                compact: true,
                                firstTapNoteStore: noteStore,
                                testTapPublisher13774: tapSecond
                            )
                        }
                        HStack(spacing: 12) {
                            Text("Yes 41%")
                                .font(.subheadline.weight(.bold))
                                .foregroundStyle(.primary)
                            Text("No 59%")
                                .font(.subheadline.weight(.semibold))
                                .foregroundStyle(.secondary)
                        }
                    }
                    .padding(12)
                    .background(RoundedRectangle(cornerRadius: 14).fill(Color.cardBackground))
                    .recordFrame13774("sibling")
                }
                .padding(16)
                .padding(.bottom, PinFeedbackToast.bottomClearance(horizontalSizeClass: .compact))
            }
            .frame(maxWidth: .infinity, maxHeight: .infinity)

            if let banner = noteStore.activeBanner {
                FirstTapActionNoteBannerView13774(banner: banner)
                    .recordFrame13774("banner")
                    .padding(.horizontal, 16)
                    .padding(.bottom, PinFeedbackToast.bottomClearance(horizontalSizeClass: .compact))
            }

            SimulatedTabBarStrip13774()
        }
        .frame(maxWidth: .infinity, maxHeight: .infinity)
        .background(Color(.systemGroupedBackground))
        .onPreferenceChange(FrameMapKey13774.self) { updated in
            for (k, v) in updated { recorder.frames[k] = v }
        }
        .environmentObject(pinManager)
    }
}

private struct FollowRowHarness13774: View {
    @ObservedObject var followManager: FollowManager295A
    @ObservedObject var alertsPrompt: GameAlertsPromptController295A
    @ObservedObject var noteStore: FirstTapActionNoteStore13774
    let tapFirst: AnyPublisher<Void, Never>
    let tapSecond: AnyPublisher<Void, Never>
    let recorder: FrameRecorder13774

    var body: some View {
        ZStack(alignment: .bottom) {
            ScrollView {
                VStack(alignment: .leading, spacing: 12) {
                    Text("#13774 FOLLOW NOTE")
                        .font(.caption2.weight(.bold))
                        .foregroundStyle(.secondary)
                        .fixedSize(horizontal: false, vertical: true)

                    HStack {
                        Text("Harbor United")
                            .font(.subheadline.weight(.semibold))
                            .fixedSize(horizontal: false, vertical: true)
                            .recordFrame13774("followTitle")
                        Spacer()
                        FollowButton295A(
                            subject: .team(slug: "harbor-united", teamId: 20, name: "Harbor United", sportKey: "soccer"),
                            compact: true,
                            firstTapNoteStore: noteStore,
                            followNoteMessageOverride: nil,
                            testTapPublisher13774: tapFirst
                        )
                        .recordFrame13774("followButton")
                    }
                    .padding(12)
                    .background(RoundedRectangle(cornerRadius: 14).fill(Color.cardBackground))
                    .recordFrame13774("followRow")

                    HStack {
                        Text("Eastside")
                            .font(.subheadline.weight(.semibold))
                            .fixedSize(horizontal: false, vertical: true)
                        Spacer()
                        FollowButton295A(
                            subject: .team(slug: "eastside-athletic", teamId: 30, name: "Eastside", sportKey: "soccer"),
                            compact: true,
                            firstTapNoteStore: noteStore,
                            followNoteMessageOverride: nil,
                            testTapPublisher13774: tapSecond
                        )
                    }
                    .padding(12)
                    .background(RoundedRectangle(cornerRadius: 14).fill(Color.cardBackground))
                    .recordFrame13774("followSibling")
                }
                .padding(16)
                .padding(.bottom, PinFeedbackToast.bottomClearance(horizontalSizeClass: .compact))
            }
            .frame(maxWidth: .infinity, maxHeight: .infinity)

            if let banner = noteStore.activeBanner {
                FirstTapActionNoteBannerView13774(banner: banner)
                    .recordFrame13774("banner")
                    .padding(.horizontal, 16)
                    .padding(.bottom, PinFeedbackToast.bottomClearance(horizontalSizeClass: .compact))
            }

            SimulatedTabBarStrip13774()
        }
        .frame(maxWidth: .infinity, maxHeight: .infinity)
        .background(Color(.systemGroupedBackground))
        .onPreferenceChange(FrameMapKey13774.self) { updated in
            for (k, v) in updated { recorder.frames[k] = v }
        }
        .environment(\.followManager295A, followManager)
        .environment(\.gameAlertsPrompt295A, alertsPrompt)
    }
}

private struct SimulatedTabBarStrip13774: View {
    var body: some View {
        HStack {
            Spacer()
            Label("Discover", systemImage: "flame.fill").font(.caption2)
            Spacer()
            Label("Sports", systemImage: "sportscourt").font(.caption2)
            Spacer()
            Label("My Stuff", systemImage: "bookmark.fill").font(.caption2)
            Spacer()
        }
        .foregroundStyle(.secondary)
        .frame(height: 54)
        .background(.bar)
        .overlay(alignment: .top) { Divider() }
    }
}
