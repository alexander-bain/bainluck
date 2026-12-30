import SwiftUI
import UIKit
import XCTest
@testable import Bain_Luck

/// `#15273` / `#16825` — Native iOS Daily 15-card "Your Call Sheet" finished screen:
/// 1. Pure Swift `DailyGameCallHighlights` unit coverage (mixed tap + slider rounds, tie-breaking,
///    perfect run, open near-certain `>99%` preservation, global rank/percentile pill, single-card
///    canonical deep-link URL and spoiler-free share copy).
/// 2. iPhone Simulator coverage (`390pt` default + `AX5`): hero pill hold-still (`<= 1.0pt`),
///    zero drawn ellipsis in "Your Call Sheet", dual-mode share toggle defaulting to
///    "Challenge on all 15", switching to "Send this card", and `#16981` solo "Everyone today"
///    leaderboard staying auto-expanded directly beneath Section 2.
@MainActor
final class DailyGameCallSheet15273Tests: XCTestCase {

    private final class HostedWindow {
        let window: UIWindow
        let host: UIViewController

        init(window: UIWindow, host: UIViewController) {
            self.window = window
            self.host = host
        }

        func layout(loops: Int = 6) async {
            for _ in 0..<loops {
                host.view.setNeedsLayout()
                host.view.layoutIfNeeded()
                await Task.yield()
                try? await Task.sleep(for: .milliseconds(25))
            }
            host.view.setNeedsLayout()
            host.view.layoutIfNeeded()
        }

        func tearDown() {
            window.isHidden = true
            window.rootViewController = nil
        }
    }

    private nonisolated final class Gate: @unchecked Sendable {
        private let lock = NSLock()
        private var continuations: [CheckedContinuation<Void, Never>] = []
        private var opened = false

        func wait() async {
            if lock.withLock({ opened }) { return }
            await withCheckedContinuation { cont in
                let now = lock.withLock { () -> Bool in
                    if opened { return true }
                    continuations.append(cont)
                    return false
                }
                if now { cont.resume() }
            }
        }

        func open() {
            let pending = lock.withLock { () -> [CheckedContinuation<Void, Never>] in
                opened = true
                let list = continuations
                continuations.removeAll()
                return list
            }
            for cont in pending { cont.resume() }
        }
    }

    override class func setUp() {
        super.setUp()
        setAutomation(true)
        DailyGameAXTreeCall227.ensureAutomationEnabled()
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

    private func makeFifteenCardEdition() throws -> DailyGameEdition12619 {
        let day = DailyGameBadge625A.pacificDayString(for: Date())
        let json = """
        {
          "day": "\(day)",
          "today_day": "\(day)",
          "is_today": true,
          "edition_code": "CS15",
          "frozen_at": "\(day)T14:00:00Z",
          "pack": {
            "id": "\(day)",
            "code": "CS15",
            "asOf": "Thu Dec 10, 6:00 AM PT",
            "perRound": 5,
            "steps": [
              {"name": "Easy", "how": "Tap your answer."},
              {"name": "Medium", "how": "Choose the chance."},
              {"name": "Hard", "how": "Slide to the number."}
            ],
            "coinTaps": [0, 0, 0, 0, 0, 0, 0, 0, 0, 0, null, null, null, null, null],
            "topics": ["Sports", "Macro", "Weather"],
            "cards": [
              {"id":"c01","kind":"side","flavor":"side","ours":false,"topic":"Sports","emoji":"🏀","prompt":"Home team opens with a win","short":"Opener","context":"Invented line.","answer":60},
              {"id":"c02","kind":"side","flavor":"side","ours":false,"topic":"Weather","emoji":"☀️","prompt":"Clear skies at noon","short":"Clear","context":"Invented forecast.","answer":88},
              {"id":"c03","kind":"versus","flavor":"versus","ours":false,"topic":"Sports","emoji":"⚽","prompt":"Which outcome is more likely?","short":"North, or South","context":"Invented match.","options":[{"label":"North FC","short":"North","percent":72},{"label":"South FC","short":"South","percent":28}]},
              {"id":"c04","kind":"four","flavor":"four","ours":false,"topic":"Macro","emoji":"📈","prompt":"Rate holds steady","short":"Rate","context":"Invented macro.","answer":42,"options":[18,42,67,85]},
              {"id":"c05","kind":"leader","flavor":"leader","ours":false,"topic":"Sports","emoji":"⛳","prompt":"Who leads after round one?","short":"Leader","context":"Invented field.","options":[{"label":"Maya","short":"Maya","percent":55},{"label":"Devon","short":"Devon","percent":25},{"label":"Nora","short":"Nora","percent":12},{"label":"Theo","short":"Theo","percent":8}]},
              {"id":"c06","kind":"chance","flavor":"straight","ours":false,"topic":"Sports","emoji":"🏒","prompt":"Club reaches the final","short":"Final","context":"Invented series.","answer":50},
              {"id":"c07","kind":"chance","flavor":"straight","ours":false,"topic":"Macro","emoji":"🏛️","prompt":"Policy bill passes this month","short":"Bill","context":"Invented vote.","answer":84},
              {"id":"c08","kind":"chance","flavor":"straight","ours":false,"topic":"Weather","emoji":"🌧️","prompt":"Rain arrives before dusk","short":"Rain","context":"Invented front.","answer":100},
              {"id":"c09","kind":"count","flavor":"count","ours":false,"topic":"Sports","emoji":"🎾","prompt":"How many seeded players advance?","short":"Seeds","context":"Invented draw.","answer":4,"max":8,"step":4},
              {"id":"c10","kind":"duo","flavor":"duo","ours":false,"topic":"Sports","emoji":"⚾","prompt":"Chance for both clubs to score early","short":"Early","context":"Invented slate.","parts":[{"label":"East","percent":65,"answer":65},{"label":"West","percent":35,"answer":35}]},
              {"id":"c11","kind":"chance","flavor":"straight","ours":false,"topic":"Macro","emoji":"💵","prompt":"Index closes above the mark","short":"Index","context":"Invented close.","answer":50},
              {"id":"c12","kind":"chance","flavor":"straight","ours":false,"topic":"Weather","emoji":"💨","prompt":"Gusts top thirty miles per hour","short":"Gusts","context":"Invented wind.","answer":32},
              {"id":"c13","kind":"chance","flavor":"straight","ours":false,"topic":"Sports","emoji":"🏈","prompt":"Visitor wins by two scores","short":"Visitor","context":"Invented spread.","answer":26},
              {"id":"c14","kind":"chance","flavor":"straight","ours":false,"topic":"Macro","emoji":"📊","prompt":"Quarterly growth tops forecast","short":"Growth","context":"Invented print.","answer":73},
              {"id":"c15","kind":"chance","flavor":"straight","ours":false,"topic":"Sports","emoji":"🥊","prompt":"Bout reaches the final round","short":"Final round","context":"Invented card.","answer":61}
            ]
          }
        }
        """
        return try JSONDecoder().decode(DailyGameEdition12619.self, from: Data(json.utf8))
    }

    private func makeDefaults(_ tag: String) -> (UserDefaults, String) {
        let suite = "CallSheet15273.\(tag).\(UUID().uuidString)"
        let defaults = UserDefaults(suiteName: suite)!
        defaults.removePersistentDomain(forName: suite)
        return (defaults, suite)
    }

    private func mount<V: View>(
        _ view: V,
        size: DynamicTypeSize,
        width: CGFloat = 390,
        height: CGFloat? = nil
    ) -> HostedWindow {
        let resolvedHeight = height ?? (size.isAccessibilitySize ? 4200 : 2600)
        let bounds = CGRect(x: 0, y: 0, width: width, height: resolvedHeight)
        let scene = UIApplication.shared.connectedScenes.compactMap { $0 as? UIWindowScene }.first
        let window = scene.map { UIWindow(windowScene: $0) } ?? UIWindow(frame: bounds)
        window.frame = bounds
        window.overrideUserInterfaceStyle = .light
        let host = hostForMeasurement(
            view
                .environment(\.colorScheme, .light)
                .environment(\.horizontalSizeClass, .compact)
                .frame(width: width, height: resolvedHeight),
            at: size
        )
        host.safeAreaRegions = []
        host.overrideUserInterfaceStyle = .light
        host.traitOverrides.horizontalSizeClass = .compact
        host.view.frame = bounds
        window.rootViewController = host
        window.makeKeyAndVisible()
        return HostedWindow(window: window, host: host)
    }

    private func walkAX(in root: UIView, visit: (NSObject) -> Void) {
        var visited = Set<ObjectIdentifier>()
        func walk(_ obj: NSObject) {
            let oid = ObjectIdentifier(obj)
            guard visited.insert(oid).inserted else { return }
            visit(obj)
            if let els = obj.accessibilityElements as? [NSObject] {
                for el in els { walk(el) }
            }
            let count = obj.accessibilityElementCount()
            if count != NSNotFound, count > 0 {
                for i in 0..<min(count, 250) {
                    if let el = obj.accessibilityElement(at: i) as? NSObject { walk(el) }
                }
            }
            if let v = obj as? UIView {
                for sub in v.subviews { walk(sub) }
            }
        }
        walk(root)
    }

    private func identifier(of obj: NSObject) -> String {
        if let id = (obj as? UIAccessibilityIdentification)?.accessibilityIdentifier, !id.isEmpty {
            return id
        }
        if obj.responds(to: NSSelectorFromString("accessibilityIdentifier")),
           let id = obj.value(forKey: "accessibilityIdentifier") as? String, !id.isEmpty {
            return id
        }
        return ""
    }

    private func rectsById(in root: UIView) -> [String: CGRect] {
        var map: [String: CGRect] = [:]
        walkAX(in: root) { obj in
            let id = identifier(of: obj)
            guard !id.isEmpty, obj.accessibilityFrame != .zero else { return }
            if map[id] == nil {
                map[id] = obj.accessibilityFrame
            }
        }
        return map
    }

    private func findButton(id targetId: String, in root: UIView) -> NSObject? {
        var found: NSObject?
        walkAX(in: root) { obj in
            guard found == nil else { return }
            if identifier(of: obj) == targetId {
                found = obj
            }
        }
        return found
    }

    private func pumpUntil(_ hosted: HostedWindow, timeout: TimeInterval = 5.0, _ condition: () -> Bool) async -> Bool {
        let deadline = Date().addingTimeInterval(timeout)
        while Date() < deadline {
            hosted.host.view.setNeedsLayout()
            hosted.host.view.layoutIfNeeded()
            if condition() { return true }
            await Task.yield()
            try? await Task.sleep(for: .milliseconds(35))
        }
        return condition()
    }

    // MARK: - Pure model tests

    func testCallHighlightsSelectsSharpestTieBreakAndBiggestTwistAcrossAll15Cards() throws {
        let edition = try makeFifteenCardEdition()
        let pack = edition.pack
        // c06 (50%) and c07 (84%) both hit exact 20 pts / 0 miss -> tie breaks toward harder non-50% card (c07).
        // c13 (world 26%) guessed at 90% -> miss 64 -> biggestTwist.
        let answers: [Int?] = [
            1, // c01 side (60%) right
            0, // c02 side (88%) wrong (miss 38)
            0, // c03 versus (North 72%) right
            1, // c04 four (42%) right
            0, // c05 leader (Maya 55%) right
            50, // c06 chance (50%) exact 20 pts
            84, // c07 chance (84%) exact 20 pts (harder than 50%)
            100, // c08 chance (100% -> ">99%") exact 20 pts (hardest: abs(100-50)=50!)
            4, // c09 count (4 of 8) exact 20 pts
            65 * 101 + 35, // c10 duo (65/35) exact 20 pts
            50, // c11 chance (50%) exact 20 pts
            30, // c12 chance (32%) miss 2
            90, // c13 chance (26%) miss 64 -> biggestTwist
            70, // c14 chance (73%) miss 3
            60, // c15 chance (61%) miss 1
        ]

        let highlights = DailyGameCallHighlights.compute(pack: pack, answers: answers)
        XCTAssertFalse(highlights.isPerfectRun)
        XCTAssertEqual(highlights.sharpestCall?.id, "c08", "Hardest non-50% exact slider must win tie-break")
        XCTAssertEqual(highlights.sharpestCall?.worldDisplay, ">99%", "Open near-certain 100 must display as >99%")
        XCTAssertEqual(highlights.sharpestCall?.points, 20)
        XCTAssertEqual(highlights.biggestTwist?.id, "c13", "Largest probability gap (64 pts) must be biggestTwist")
        XCTAssertEqual(highlights.biggestTwist?.miss, 64)
        XCTAssertEqual(highlights.biggestTwist?.yourCallDisplay, "90%")
        XCTAssertEqual(highlights.biggestTwist?.worldDisplay, "26%")

        // Check c06 vs c07 tie-break without c08 exact.
        var noC08Exact = answers
        noC08Exact[7] = 95
        let h2 = DailyGameCallHighlights.compute(pack: pack, answers: noC08Exact)
        XCTAssertEqual(h2.sharpestCall?.id, "c07", "84% exact card beats 50% exact card on tie-break")
    }

    func testCallHighlightsHandlesPerfectRunAndOpenNearCertainPercent() throws {
        let edition = try makeFifteenCardEdition()
        let pack = edition.pack
        let perfectAnswers = pack.cards.map { Optional(DailyGameScoring12619.fullGuess($0)) }

        let highlights = DailyGameCallHighlights.compute(pack: pack, answers: perfectAnswers)
        XCTAssertTrue(highlights.isPerfectRun)
        XCTAssertEqual(highlights.sharpestCall?.id, "c08")
        XCTAssertEqual(highlights.sharpestCall?.worldDisplay, ">99%")
        XCTAssertNotNil(highlights.biggestTwist)
        XCTAssertNotEqual(highlights.biggestTwist?.id, highlights.sharpestCall?.id, "Perfect run picks a distinct closest call")
        XCTAssertEqual(highlights.biggestTwist?.miss, 0)
        XCTAssertEqual(DailyGameCallHighlights.displayPercent(100), ">99%")
        XCTAssertEqual(DailyGameCallHighlights.displayPercent(100, isOpenNearCertain: false), "100%")
        XCTAssertEqual(DailyGameCallHighlights.displayPercent(42), "42%")
    }

    func testGlobalRankPillAndSingleCardShareURL() throws {
        XCTAssertNil(DailyGameCallHighlights.globalRankPillText(rank: 0, totalCount: 10, isToday: true))
        XCTAssertNil(DailyGameCallHighlights.globalRankPillText(rank: 11, totalCount: 10, isToday: true))
        XCTAssertEqual(DailyGameCallHighlights.globalRankPillText(rank: 1, totalCount: 1, isToday: true), "#1 of 1 today")
        XCTAssertEqual(DailyGameCallHighlights.globalRankPillText(rank: 1, totalCount: 1, isToday: false), "#1 of 1")
        XCTAssertEqual(DailyGameCallHighlights.globalRankPillText(rank: 1, totalCount: 20, isToday: true), "#1 of 20 · Top 5%")
        XCTAssertEqual(DailyGameCallHighlights.globalRankPillText(rank: 5, totalCount: 20, isToday: true), "#5 of 20 · Top 25%")
        XCTAssertEqual(DailyGameCallHighlights.globalRankPillText(rank: 15, totalCount: 20, isToday: true), "#15 of 20 today")

        let edition = try makeFifteenCardEdition()
        let answers: [Int?] = [
            1, 0, 0, 1, 0,
            50, 84, 100, 4, 65 * 101 + 35,
            50, 30, 90, 70, 60,
        ]
        // Overall highlights still include Round 2/3 sliders (c08, c13), while single-card share
        // choices stay strictly restricted to supported tap cards 1...5 (matching oneQuestion.ts).
        let shareable = DailyGameCallHighlights.shareableSingleCardHighlights(pack: edition.pack, answers: answers)
        XCTAssertFalse(shareable.isEmpty)
        XCTAssertLessThanOrEqual(shareable.count, 2)
        for item in shareable {
            XCTAssertTrue(DailyGameCallHighlights.supportedSingleCardNumbers.contains(item.cardIndex + 1))
            XCTAssertTrue(DailyGameScoring12619.isTap(item.card))
            XCTAssertNotEqual(item.id, "c13", "Slider card 13 must not be offered for single-card share until web/iOS support lands")
            XCTAssertNotEqual(item.id, "c08", "Slider card 8 must not be offered for single-card share")
        }

        // Round-trip: card 4 tap card emits card=4, c=c04, ask=1 (never defaulting to card 1).
        let card4 = edition.pack.cards[3]
        let card4Highlight = DailyGameCallHighlightCard(
            id: card4.id,
            cardIndex: 3,
            card: card4,
            guess: 1,
            points: 15,
            maxPoints: 15,
            miss: 0,
            hardnessScore: 58,
            yourCallDisplay: "42%",
            worldDisplay: "42%"
        )
        let url = DailyGameCallHighlights.singleCardShareURL(card: card4, cardIndex: 3, guess: 1, day: edition.day)
        XCTAssertEqual(url.scheme, "https")
        XCTAssertEqual(url.host, "www.bainluck.com")
        XCTAssertEqual(url.path, "/guess")
        let items = Dictionary(uniqueKeysWithValues: (URLComponents(url: url, resolvingAgainstBaseURL: false)?.queryItems ?? []).map { ($0.name, $0.value ?? "") })
        XCTAssertEqual(items["day"], edition.day)
        XCTAssertEqual(items["card"], "4", "Outgoing URL must emit 1-based card=4 so web opens card 4 instead of card 1")
        XCTAssertEqual(items["c"], "c04")
        XCTAssertEqual(items["ask"], "1")
        XCTAssertEqual(items["utm_source"], "share")
        XCTAssertEqual(items["utm_medium"], "native")
        XCTAssertEqual(items["utm_campaign"], "game")
        XCTAssertEqual(items["content_type"], "game")
        XCTAssertEqual(items["item_id"], edition.day)
        XCTAssertEqual(items["utm_content"], "single_card_call")
        XCTAssertNil(items["group"])

        let text = DailyGameCallHighlights.singleCardShareText(highlight: card4Highlight, day: edition.day)
        XCTAssertTrue(text.contains("My call: 42%."))
        XCTAssertTrue(text.contains("card=4"))
        XCTAssertTrue(text.contains(url.absoluteString))

        // Native link round-trip via NavigationCoordinator (two distinct single-card links,
        // missing card default to 1, unsupported card=13 / card=6 rejected, group link unchanged).
        let coordinator = NavigationCoordinator()
        coordinator.dailyGameEnabledForTabRouting = true

        XCTAssertTrue(coordinator.handleURL(url))
        XCTAssertEqual(coordinator.selectedTab, .play)
        XCTAssertEqual(coordinator.playDoorPath, [.daily])
        XCTAssertNil(coordinator.activeDailyGameGroupCode)
        XCTAssertEqual(
            coordinator.pendingDailyFriendCardLink15273,
            DailyFriendCardLink15273(day: edition.day, cardNumber: 4, cardIndex: 3, ask: 1)
        )

        let card2URL = DailyGameCallHighlights.singleCardShareURL(card: edition.pack.cards[1], cardIndex: 1, guess: 0, day: edition.day)
        XCTAssertTrue(coordinator.handleURL(card2URL))
        XCTAssertEqual(
            coordinator.pendingDailyFriendCardLink15273,
            DailyFriendCardLink15273(day: edition.day, cardNumber: 2, cardIndex: 1, ask: 0)
        )

        let missingCardURL = try XCTUnwrap(URL(string: "https://www.bainluck.com/guess?day=\(edition.day)&ask=0"))
        XCTAssertTrue(coordinator.handleURL(missingCardURL))
        XCTAssertEqual(
            coordinator.pendingDailyFriendCardLink15273,
            DailyFriendCardLink15273(day: edition.day, cardNumber: 1, cardIndex: 0, ask: 0)
        )

        let unsupportedCard13URL = try XCTUnwrap(URL(string: "https://www.bainluck.com/guess?day=\(edition.day)&card=13&ask=5"))
        XCTAssertTrue(coordinator.handleURL(unsupportedCard13URL))
        XCTAssertNil(coordinator.pendingDailyFriendCardLink15273, "Unsupported card=13 must not fall back to card 1")

        let unsupportedCard6URL = try XCTUnwrap(URL(string: "https://www.bainluck.com/guess?day=\(edition.day)&card=6&ask=2"))
        XCTAssertTrue(coordinator.handleURL(unsupportedCard6URL))
        XCTAssertNil(coordinator.pendingDailyFriendCardLink15273, "Unsupported card=6 must not fall back to card 1")

        let groupURL = try XCTUnwrap(URL(string: "https://www.bainluck.com/guess?group=crew15273&day=\(edition.day)"))
        XCTAssertTrue(coordinator.handleURL(groupURL))
        XCTAssertEqual(coordinator.activeDailyGameGroupCode, "crew15273")
        XCTAssertNil(coordinator.pendingDailyFriendCardLink15273, "Ordinary group link must remain unchanged")

        // Verify exact comparePicks parity with oneQuestion.ts.
        XCTAssertEqual(DailyFriendCardLink15273.comparePicks(mine: 1, friend: 1, right: 1), "You and your friend both got it.")
        XCTAssertEqual(DailyFriendCardLink15273.comparePicks(mine: 0, friend: 0, right: 1), "You and your friend both missed it.")
        XCTAssertEqual(DailyFriendCardLink15273.comparePicks(mine: 1, friend: 0, right: 1), "You got it. Your friend didn't.")
        XCTAssertEqual(DailyFriendCardLink15273.comparePicks(mine: 0, friend: 1, right: 1), "Your friend got this one.")
        XCTAssertEqual(DailyFriendCardLink15273.comparePicks(mine: 0, friend: 2, right: 1), "Neither of you got it.")
    }

    func testNativeFriendCardLinkDisplaysComparisonOnlyOnMatchingCard() async throws {
        let edition = try makeFifteenCardEdition()
        let link = DailyFriendCardLink15273(day: edition.day, cardNumber: 4, cardIndex: 3, ask: 1)

        // Matching reveal on card 4 (index 3) shows comparison.
        let (defaults1, suite1) = makeDefaults("FriendCompareMatch")
        defer { defaults1.removePersistentDomain(forName: suite1) }
        let vm1 = DailyGameViewModel12619(tracker: DailyGameReturnPing12619(defaults: defaults1, deliveryAllowed: { false }), runClockLoop: false)
        vm1.seedForTesting(edition, startAtIndex: 3, answers: [1, 1, 0], phase: .playingCard, betCheckCompletedOnDevice: true)
        vm1.selectTapOption(2)
        vm1.lockInCurrentAnswer()
        let hostMatch = mount(
            NavigationStack {
                DailyGameView12619(
                    vm: vm1,
                    isSignedIn: false,
                    groupStore: DailyGameGroupStore12619(defaults: defaults1),
                    friendCardLink15273: link
                )
            },
            size: .large,
            height: 1100
        )
        defer { hostMatch.tearDown() }
        let matched = await pumpUntil(hostMatch) {
            rectsById(in: hostMatch.host.view)["dailyGame12619.friendCardComparison"] != nil
        }
        XCTAssertTrue(matched, "Card 4 reveal must show friend comparison for card=4 link")
        let matchText = DailyGameAXTreeCall227.collectScrollAwareStrings(in: hostMatch.host).joined(separator: " | ")
        XCTAssertTrue(matchText.contains("Friend said 42%. Your friend got this one."), "Got: \(matchText)")

        // Non-matching reveal on card 1 (index 0) must NOT show card 4's friend comparison.
        let (defaults2, suite2) = makeDefaults("FriendCompareOther")
        defer { defaults2.removePersistentDomain(forName: suite2) }
        let vm2 = DailyGameViewModel12619(tracker: DailyGameReturnPing12619(defaults: defaults2, deliveryAllowed: { false }), runClockLoop: false)
        vm2.seedForTesting(edition, startAtIndex: 0, answers: [], phase: .playingCard, betCheckCompletedOnDevice: true)
        vm2.selectTapOption(1)
        vm2.lockInCurrentAnswer()
        let hostOther = mount(
            NavigationStack {
                DailyGameView12619(
                    vm: vm2,
                    isSignedIn: false,
                    groupStore: DailyGameGroupStore12619(defaults: defaults2),
                    friendCardLink15273: link
                )
            },
            size: .large,
            height: 1100
        )
        defer { hostOther.tearDown() }
        await hostOther.layout()
        XCTAssertNil(rectsById(in: hostOther.host.view)["dailyGame12619.friendCardComparison"], "Card 4 link must not leak onto card 1 reveal")
    }

    // MARK: - Simulator UI tests (390pt default + AX5)

    func testHeroRankPillHoldsStillAndCallSheetDualShareKeepsSoloLeaderboardExpanded() async throws {
        let edition = try makeFifteenCardEdition()
        let answers: [Int?] = [
            1, 0, 0, 1, 0,
            50, 84, 100, 4, 65 * 101 + 35,
            50, 30, 90, 70, 60,
        ]

        for size in [DynamicTypeSize.large, DynamicTypeSize.accessibility5] {
            let label = size.isAccessibilitySize ? "AX5" : "390-default"
            let (defaults, suite) = makeDefaults("HeroUI.\(label)")
            defer { defaults.removePersistentDomain(forName: suite) }

            let tracker = DailyGameReturnPing12619(defaults: defaults, deliveryAllowed: { false })
            let store = DailyGameGroupStore12619(defaults: defaults)
            store.saveBoardName("Maya")
            let groupVM = DailyGameGroupBoardViewModel12619(loader: { code, _ in
                DailyGameGroupBoardResponse12619(day: edition.day, editionCode: edition.editionCode, groupCode: code, entries: [])
            })

            let gate = Gate()
            let pubVM = DailyGamePublicBoardViewModel12619(loader: { _, _, _, _ in
                await gate.wait()
                return DailyGamePublicBoardResponse12619(
                    day: edition.day,
                    editionCode: edition.editionCode,
                    steps: [
                        DailyGamePublicBoardStep12619(name: "Easy"),
                        DailyGamePublicBoardStep12619(name: "Medium"),
                        DailyGamePublicBoardStep12619(name: "Hard"),
                    ],
                    totalCount: 20,
                    page: 1,
                    pageSize: 20,
                    totalPages: 1,
                    entries: [
                        DailyGamePublicBoardEntry12619(entryId: 101, rank: 3, nickname: "Maya", points: 174, stepPoints: [55, 60, 59], stepLabels: ["55", "60", "59"]),
                        DailyGamePublicBoardEntry12619(entryId: 202, rank: 1, nickname: "Devon", points: 210, stepPoints: [60, 75, 75], stepLabels: ["60", "75", "75"]),
                    ],
                    me: DailyGamePublicBoardEntry12619(entryId: 101, rank: 3, nickname: "Maya", points: 174, stepPoints: [55, 60, 59], stepLabels: ["55", "60", "59"]),
                    pureLuck: DailyGamePublicBoardPureLuck12619(rank: 15, points: 100, stepPoints: [30, 35, 35], stepLabels: ["30", "35", "35"])
                )
            })

            let gameVM = DailyGameViewModel12619(tracker: tracker, runClockLoop: false)
            gameVM.seedForTesting(edition, startAtIndex: 14, answers: answers, phase: .finished)

            let hosted = mount(
                NavigationStack {
                    DailyGameView12619(
                        vm: gameVM,
                        isSignedIn: false,
                        playerName: "Maya",
                        groupCode: nil,
                        groupBoardVM: groupVM,
                        groupStore: store,
                        publicBoardVM: pubVM
                    )
                },
                size: size
            )
            defer { hosted.tearDown() }
            await hosted.layout()

            let beforeMap = rectsById(in: hosted.host.view)
            let challengeBefore = try XCTUnwrap(beforeMap["dailyGame12619.challengeHero"], "[\(label)] Missing challengeHero before load")
            let rankSlotBefore = try XCTUnwrap(beforeMap["dailyGame12619.dayRankSlot"], "[\(label)] Missing dayRankSlot before load")
            XCTAssertNotNil(beforeMap["dailyGame12619.callHighlights"], "[\(label)] Call Sheet highlights must render immediately")

            gate.open()
            let loaded = await pumpUntil(hosted) {
                let map = rectsById(in: hosted.host.view)
                return map["dailyGame12619.heroGlobalRankPill"] != nil && map["dailyGame.publicBoardCard"] != nil
            }
            XCTAssertTrue(loaded, "[\(label)] Hero global rank pill and solo Everyone today board must appear once loaded")

            let afterMap = rectsById(in: hosted.host.view)
            let challengeAfter = try XCTUnwrap(afterMap["dailyGame12619.challengeHero"])
            let rankSlotAfter = try XCTUnwrap(afterMap["dailyGame12619.dayRankSlot"])
            let pubRect = try XCTUnwrap(afterMap["dailyGame.publicBoardCard"])
            XCTAssertEqual(challengeAfter.minY, challengeBefore.minY, accuracy: 1.0, "[\(label)] Hero pill reservation must keep challengeHero within 1pt")
            XCTAssertEqual(rankSlotAfter.midY, rankSlotBefore.midY, accuracy: 1.0, "[\(label)] dayRankSlot must stay within 1pt")
            XCTAssertLessThan(challengeAfter.maxY, pubRect.minY, "[\(label)] Solo Everyone today stays directly beneath Section 2")

            let strings = DailyGameAXTreeCall227.collectScrollAwareStrings(in: hosted.host).joined(separator: " | ")
            XCTAssertTrue(strings.contains("#3 of 20 · Top 15%"), "[\(label)] Expected hero rank/percentile pill: \(strings)")
            XCTAssertTrue(strings.contains("Your sharpest call"), "[\(label)] Expected sharpest call badge: \(strings)")
            XCTAssertTrue(strings.contains("Biggest twist"), "[\(label)] Expected biggest twist badge: \(strings)")
            XCTAssertTrue(strings.contains(">99%"), "[\(label)] Open near-certain row must show >99%: \(strings)")
            XCTAssertTrue(strings.contains("Send challenge"), "[\(label)] Default mode must keep Challenge on all 15 CTA visible: \(strings)")

            // Switch segmented toggle to "Send this card" -> exposes single-card share button.
            let singleToggle = try XCTUnwrap(findButton(id: "dailyGame12619.shareMode.singleCard", in: hosted.host.view))
            XCTAssertTrue(singleToggle.accessibilityActivate())
            let switched = await pumpUntil(hosted) {
                rectsById(in: hosted.host.view)["dailyGame12619.sendSingleCardButton"] != nil
            }
            XCTAssertTrue(switched, "[\(label)] Switching share mode must show Send this card button")
        }
    }
}
