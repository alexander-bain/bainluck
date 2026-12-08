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

    func testFollowPersistsTeamLeagueAndSetAcrossRelaunchesSignedOutAndSignedIn() {
        let suite = "FirstTapPinAndFollowNote13774Tests.Persist.\(UUID().uuidString)"
        guard let defaults = UserDefaults(suiteName: suite) else {
            return XCTFail("Failed to allocate isolated UserDefaults")
        }
        defer { defaults.removePersistentDomain(forName: suite) }

        let team = FollowedSubject295A.team(slug: "northbridge-rovers", teamId: 401, name: "Northbridge Rovers", sportKey: "soccer")
        let league = FollowedSubject295A.league(slug: "nba", sportKey: "basketball_nba", name: "NBA")
        let setSubject = FollowedSubject295A.set(slug: "winter-finals", setKind: .tournament, name: "Winter Finals")

        // Signed out follow of team, league, and set
        let manager1 = FollowManager295A(defaults: defaults, initialSubjects: [])
        manager1.setAuthenticated(false, userID: nil)
        XCTAssertTrue(manager1.toggle(team))
        XCTAssertTrue(manager1.toggle(league))
        XCTAssertTrue(manager1.toggle(setSubject))

        // Relaunch signed out -> all three remain followed for My Stuff
        let relaunchedGuest = FollowManager295A(defaults: defaults)
        relaunchedGuest.setAuthenticated(false, userID: nil)
        XCTAssertTrue(relaunchedGuest.isFollowing(team))
        XCTAssertTrue(relaunchedGuest.isFollowing(league))
        XCTAssertTrue(relaunchedGuest.isFollowing(setSubject))
        XCTAssertTrue(relaunchedGuest.subjects.allSatisfy(FollowSupportPolicy14244.isSupportedForMyStuff))

        // Relaunch signed in -> all three stay followed for My Stuff
        let relaunchedSignedIn = FollowManager295A(defaults: defaults)
        relaunchedSignedIn.setAuthenticated(true, userID: "reader-relaunch")
        XCTAssertTrue(relaunchedSignedIn.isFollowing(team))
        XCTAssertTrue(relaunchedSignedIn.isFollowing(league))
        XCTAssertTrue(relaunchedSignedIn.isFollowing(setSubject))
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
            }
            .padding(16)
            .environmentObject(pinManager),
            width: 390,
            height: 240,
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
        XCTAssertFalse(noteStore.hasShown(kind: .pin, userID: nil, isAuthenticated: false))
        XCTAssertFalse(DailyGameAXTreeCall227.strings(in: host).contains("Pinned: it stays at the top of My Stuff."))

        // Unpin market 1 -> unpin must NOT consume or show first-tap Pin note.
        pinManager.togglePin(type: "future", id: 1)
        XCTAssertFalse(noteStore.hasShown(kind: .pin, userID: nil, isAuthenticated: false))
    }

    // MARK: - Layout Stability + 390pt Simulator Renders (#13774)

    func testPinButtonFirstTapShowsOverlayWithZeroLayoutShiftAndNeverSecondTap() async throws {
        let suite = "FirstTapPinAndFollowNote13774Tests.Render.\(UUID().uuidString)"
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

        let (window, host) = mountView(harness, width: 390, height: 340, dynamicType: .large)
        settle(host)

        let baselineCard1 = frames.frames["card1"]
        let baselineSibling = frames.frames["sibling"]
        XCTAssertNotNil(baselineCard1)
        XCTAssertNotNil(baselineSibling)
        XCTAssertFalse(DailyGameAXTreeCall227.strings(in: host).contains("Pinned: it stays at the top of My Stuff."))

        // First tap on card 1 pins it, waits for save completion (bookmark.fill, not spinner), and shows inline note.
        tapFirst.send(())
        for _ in 0..<20 where pinManager.isSaving(type: "future", id: 901) {
            try await Task.sleep(for: .milliseconds(20))
        }
        settle(host)

        XCTAssertTrue(pinManager.isPinned(type: "future", id: 901))
        XCTAssertFalse(pinManager.isSaving(type: "future", id: 901))
        XCTAssertTrue(noteStore.hasShown(kind: .pin, userID: "reader-13774", isAuthenticated: true))
        let afterFirstStrings = DailyGameAXTreeCall227.strings(in: host)
        XCTAssertTrue(afterFirstStrings.contains("Pinned: it stays at the top of My Stuff."), "Missing Pin first-tap note: \(afterFirstStrings)")
        XCTAssertEqual(frames.frames["card1"], baselineCard1, "Pin overlay must add 0 pt to card height or position")
        XCTAssertEqual(frames.frames["sibling"], baselineSibling, "Pin overlay must push sibling row 0 pt")

        try writeRenderPNG(captureHost(host, size: CGSize(width: 390, height: 340)), fileName: "13774-pin-first-tap-390.png")
        window.isHidden = true
        window.rootViewController = nil

        // Second tap on card 2 in a fresh screen sharing the same person/noteStore stays quiet (note absent).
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
        let (window2, host2) = mountView(harness2, width: 390, height: 340, dynamicType: .large)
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
        XCTAssertFalse(pinManager.isSaving(type: "future", id: 902))
        let secondStrings = DailyGameAXTreeCall227.strings(in: host2)
        XCTAssertFalse(secondStrings.contains("Pinned: it stays at the top of My Stuff."), "Second pin must not re-show first-tap note: \(secondStrings)")

        try writeRenderPNG(captureHost(host2, size: CGSize(width: 390, height: 340)), fileName: "13774-pin-second-tap-390.png")
    }

    func testPinButtonFirstTapRendersCleanlyAtAX5WithoutOverflow() async throws {
        let suite = "FirstTapPinAndFollowNote13774Tests.AX5.\(UUID().uuidString)"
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

        let (window, host) = mountView(harness, width: 390, height: 520, dynamicType: .accessibility5)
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

        let ax5Strings = DailyGameAXTreeCall227.strings(in: host)
        XCTAssertTrue(ax5Strings.contains("Pinned: it stays at the top of My Stuff."), "Missing AX5 Pin note: \(ax5Strings)")
        XCTAssertEqual(frames.frames["card1"], baselineCard1, "AX5 pin overlay must add 0 pt to card height")
        XCTAssertEqual(frames.frames["sibling"], baselineSibling, "AX5 pin overlay must push sibling 0 pt")

        try writeRenderPNG(captureHost(host, size: CGSize(width: 390, height: 520)), fileName: "13774-pin-first-tap-ax5-390.png")
    }

    func testFollowButtonProductionFirstTapShowsOncePerPersonNoDialogZeroShiftAndRendersDefaultAndAX5() throws {
        let suite = "FirstTapPinAndFollowNote13774Tests.Follow.\(UUID().uuidString)"
        guard let defaults = UserDefaults(suiteName: suite) else {
            return XCTFail("Failed to allocate isolated UserDefaults")
        }
        defer { defaults.removePersistentDomain(forName: suite) }

        let noteStore = FirstTapActionNoteStore13774(defaults: defaults)
        let followManager = FollowManager295A(defaults: defaults, initialSubjects: [])
        followManager.setAuthenticated(true, userID: "follow-reader-1")
        let alertsPrompt = GameAlertsPromptController295A(defaults: defaults)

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

        let (window, host) = mountView(followView, width: 390, height: 300, dynamicType: .large)
        settle(host)

        let baseRow = frames.frames["followRow"]
        let baseSibling = frames.frames["followSibling"]
        XCTAssertNotNil(baseRow)
        XCTAssertNotNil(baseSibling)

        tapFirst.send(())
        settle(host)
        let followStrings = DailyGameAXTreeCall227.strings(in: host)
        XCTAssertTrue(
            followStrings.contains("Following: always in My Stuff from now on."),
            "Missing Decision 720 Follow note: \(followStrings)"
        )
        XCTAssertTrue(noteStore.hasShown(kind: .follow, userID: "follow-reader-1", isAuthenticated: true))
        XCTAssertEqual(frames.frames["followRow"], baseRow, "Follow overlay must push row 0 pt")
        XCTAssertEqual(frames.frames["followSibling"], baseSibling, "Follow overlay must push sibling 0 pt")
        XCTAssertNil(host.presentedViewController, "First-tap Follow note is inline only, never a dialog")

        try writeRenderPNG(captureHost(host, size: CGSize(width: 390, height: 300)), fileName: "13774-follow-first-tap-390.png")
        window.isHidden = true
        window.rootViewController = nil

        // Second person at AX5 renders cleanly with zero layout shift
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
        let (ax5Window, ax5Host) = mountView(followAX5View, width: 390, height: 700, dynamicType: .accessibility5)
        defer {
            ax5Window.isHidden = true
            ax5Window.rootViewController = nil
        }
        settle(ax5Host)

        let baseAX5Row = framesAX5.frames["followRow"]
        let baseAX5Sibling = framesAX5.frames["followSibling"]
        tapAX5.send(())
        settle(ax5Host)

        XCTAssertTrue(DailyGameAXTreeCall227.strings(in: ax5Host).contains("Following: always in My Stuff from now on."))
        XCTAssertEqual(framesAX5.frames["followRow"], baseAX5Row)
        XCTAssertEqual(framesAX5.frames["followSibling"], baseAX5Sibling)
        XCTAssertNil(ax5Host.presentedViewController)

        try writeRenderPNG(captureHost(ax5Host, size: CGSize(width: 390, height: 700)), fileName: "13774-follow-first-tap-ax5-390.png")
    }

    // MARK: - Helpers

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

private struct PinCardHarness13774: View {
    @ObservedObject var pinManager: PinManager
    let noteStore: FirstTapActionNoteStore13774
    let tapFirst: AnyPublisher<Void, Never>
    let tapSecond: AnyPublisher<Void, Never>
    let recorder: FrameRecorder13774

    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 14) {
                Text("MADE-UP CARDS · #13774 PIN FIRST-TAP NOTE")
                    .font(.caption2.weight(.bold))
                    .foregroundStyle(.secondary)

                VStack(alignment: .leading, spacing: 8) {
                    HStack(alignment: .top, spacing: 8) {
                        Text("Will Northbridge Rovers win the cup?")
                            .font(.subheadline.weight(.semibold))
                            .fixedSize(horizontal: false, vertical: true)
                        Spacer(minLength: 4)
                        PinButton(
                            type: "future",
                            id: 901,
                            compact: true,
                            firstTapNoteStore: noteStore,
                            testTapPublisher13774: tapFirst
                        )
                    }
                    HStack(spacing: 12) {
                        Text("Yes 64%")
                            .font(.subheadline.weight(.bold))
                            .foregroundStyle(.primary)
                        Text("No 36%")
                            .font(.subheadline.weight(.semibold))
                            .foregroundStyle(.secondary)
                    }
                }
                .padding(14)
                .background(
                    GeometryReader { geo in
                        RoundedRectangle(cornerRadius: 14)
                            .fill(Color.cardBackground)
                            .preference(key: FrameMapKey13774.self, value: ["card1": geo.frame(in: .global)])
                    }
                )
                .zIndex(10)

                VStack(alignment: .leading, spacing: 8) {
                    HStack(alignment: .top, spacing: 8) {
                        Text("Will Eastside Harbor finish in the top four?")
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
                .padding(14)
                .background(
                    GeometryReader { geo in
                        RoundedRectangle(cornerRadius: 14)
                            .fill(Color.cardBackground)
                            .preference(key: FrameMapKey13774.self, value: ["sibling": geo.frame(in: .global)])
                    }
                )
            }
            .padding(16)
        }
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
    let noteStore: FirstTapActionNoteStore13774
    let tapFirst: AnyPublisher<Void, Never>
    let tapSecond: AnyPublisher<Void, Never>
    let recorder: FrameRecorder13774

    var body: some View {
        VStack(alignment: .leading, spacing: 12) {
            Text("MADE-UP SUBJECTS · #13774 FOLLOW FIRST-TAP NOTE")
                .font(.caption2.weight(.bold))
                .foregroundStyle(.secondary)
                .fixedSize(horizontal: false, vertical: true)

            HStack {
                Text("Harbor United")
                    .font(.subheadline.weight(.semibold))
                    .fixedSize(horizontal: false, vertical: true)
                Spacer()
                FollowButton295A(
                    subject: .team(slug: "harbor-united", teamId: 20, name: "Harbor United", sportKey: "soccer"),
                    compact: true,
                    firstTapNoteStore: noteStore,
                    followNoteMessageOverride: nil,
                    testTapPublisher13774: tapFirst
                )
            }
            .padding(14)
            .background(
                GeometryReader { geo in
                    RoundedRectangle(cornerRadius: 14)
                        .fill(Color.cardBackground)
                        .preference(key: FrameMapKey13774.self, value: ["followRow": geo.frame(in: .global)])
                }
            )
            .zIndex(10)

            HStack {
                Text("Eastside Athletic")
                    .font(.subheadline.weight(.semibold))
                    .fixedSize(horizontal: false, vertical: true)
                Spacer()
                FollowButton295A(
                    subject: .team(slug: "eastside-athletic", teamId: 30, name: "Eastside Athletic", sportKey: "soccer"),
                    compact: true,
                    firstTapNoteStore: noteStore,
                    followNoteMessageOverride: nil,
                    testTapPublisher13774: tapSecond
                )
            }
            .padding(14)
            .background(
                GeometryReader { geo in
                    RoundedRectangle(cornerRadius: 14)
                        .fill(Color.cardBackground)
                        .preference(key: FrameMapKey13774.self, value: ["followSibling": geo.frame(in: .global)])
                }
            )
        }
        .padding(16)
        .onPreferenceChange(FrameMapKey13774.self) { updated in
            for (k, v) in updated { recorder.frames[k] = v }
        }
        .environment(\.followManager295A, followManager)
        .environment(\.gameAlertsPrompt295A, alertsPrompt)
    }
}
