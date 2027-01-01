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

    private func makeFifteenCardEditionWithLaterTap() throws -> DailyGameEdition12619 {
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
              {"id":"c07","kind":"four","flavor":"four","ours":false,"topic":"Macro","emoji":"🏛️","prompt":"Policy bill passes this month","short":"Bill","context":"Invented vote.","answer":67,"options":[18,42,67,85]},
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

    private func exportRenderIfRequested(host: UIViewController, filename: String, maxHeight: CGFloat) {
        guard let dir = ProcessInfo.processInfo.environment["CALL_SHEET_15273_RENDER_DIR"], !dir.isEmpty else {
            return
        }
        let fm = FileManager.default
        try? fm.createDirectory(atPath: dir, withIntermediateDirectories: true)
        let width = host.view.bounds.width
        let height = min(host.view.bounds.height, maxHeight)
        let targetRect = CGRect(x: 0, y: 0, width: width, height: height)
        let format = UIGraphicsImageRendererFormat()
        format.scale = 2.0
        let renderer = UIGraphicsImageRenderer(size: targetRect.size, format: format)
        let image = renderer.image { _ in
            host.view.drawHierarchy(in: host.view.bounds, afterScreenUpdates: true)
        }
        if let data = image.pngData() {
            let fileURL = URL(fileURLWithPath: dir).appendingPathComponent(filename)
            try? data.write(to: fileURL)
        }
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
        // Overall highlights and single-card share choices both support tap cards and `.chance`
        // slider cards across all 15 cards (matching PR #16988 oneQuestion.ts), excluding `.count`/`.duo`.
        let shareable = DailyGameCallHighlights.shareableSingleCardHighlights(pack: edition.pack, answers: answers)
        XCTAssertFalse(shareable.isEmpty)
        XCTAssertLessThanOrEqual(shareable.count, 2)
        for item in shareable {
            XCTAssertTrue(DailyGameCallHighlights.supportedSingleCardNumbers.contains(item.cardIndex + 1))
            XCTAssertTrue(DailyGameScoring12619.isTap(item.card) || item.card.kind == .chance)
            XCTAssertNotEqual(item.id, "c09", "Count card 9 must not be offered for single-card share")
            XCTAssertNotEqual(item.id, "c10", "Duo card 10 must not be offered for single-card share")
        }
        XCTAssertTrue(shareable.contains(where: { $0.id == "c08" }), "Chance slider card 8 must be shareable")
        XCTAssertTrue(shareable.contains(where: { $0.id == "c13" }), "Chance slider card 13 must be shareable")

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

        // Outgoing URLs for later tap card 7 and slider card 13 emit their exact card and ask values.
        let laterTapEdition = try makeFifteenCardEditionWithLaterTap()
        let card7URL = DailyGameCallHighlights.singleCardShareURL(card: laterTapEdition.pack.cards[6], cardIndex: 6, guess: 3, day: edition.day)
        let card7Items = Dictionary(uniqueKeysWithValues: (URLComponents(url: card7URL, resolvingAgainstBaseURL: false)?.queryItems ?? []).map { ($0.name, $0.value ?? "") })
        XCTAssertEqual(card7Items["card"], "7")
        XCTAssertEqual(card7Items["c"], "c07")
        XCTAssertEqual(card7Items["ask"], "3")

        let card13URL = DailyGameCallHighlights.singleCardShareURL(card: edition.pack.cards[12], cardIndex: 12, guess: 90, day: edition.day)
        let card13Items = Dictionary(uniqueKeysWithValues: (URLComponents(url: card13URL, resolvingAgainstBaseURL: false)?.queryItems ?? []).map { ($0.name, $0.value ?? "") })
        XCTAssertEqual(card13Items["card"], "13")
        XCTAssertEqual(card13Items["c"], "c13")
        XCTAssertEqual(card13Items["ask"], "90")

        // Native link round-trip via NavigationCoordinator (all 15 cards, ask 0..100, strict raw
        // regex matching with no whitespace trimming, group link unchanged).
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

        XCTAssertTrue(coordinator.handleURL(card7URL))
        XCTAssertEqual(
            coordinator.pendingDailyFriendCardLink15273,
            DailyFriendCardLink15273(day: edition.day, cardNumber: 7, cardIndex: 6, ask: 3)
        )

        XCTAssertTrue(coordinator.handleURL(card13URL))
        XCTAssertEqual(
            coordinator.pendingDailyFriendCardLink15273,
            DailyFriendCardLink15273(day: edition.day, cardNumber: 13, cardIndex: 12, ask: 90)
        )

        let missingCardURL = try XCTUnwrap(URL(string: "https://www.bainluck.com/guess?day=\(edition.day)&ask=0"))
        XCTAssertTrue(coordinator.handleURL(missingCardURL))
        XCTAssertEqual(
            coordinator.pendingDailyFriendCardLink15273,
            DailyFriendCardLink15273(day: edition.day, cardNumber: 1, cardIndex: 0, ask: 0)
        )

        let emptyCardURL = try XCTUnwrap(URL(string: "https://www.bainluck.com/guess?day=\(edition.day)&card=&ask=100"))
        XCTAssertTrue(coordinator.handleURL(emptyCardURL))
        XCTAssertEqual(
            coordinator.pendingDailyFriendCardLink15273,
            DailyFriendCardLink15273(day: edition.day, cardNumber: 1, cardIndex: 0, ask: 100)
        )

        let card15URL = try XCTUnwrap(URL(string: "https://www.bainluck.com/guess?day=\(edition.day)&card=15&ask=100"))
        XCTAssertTrue(coordinator.handleURL(card15URL))
        XCTAssertEqual(
            coordinator.pendingDailyFriendCardLink15273,
            DailyFriendCardLink15273(day: edition.day, cardNumber: 15, cardIndex: 14, ask: 100)
        )

        // Rejected: out-of-range, leading zeros, and whitespace-padded values (no trimming).
        let rejectedURLStrings = [
            "https://www.bainluck.com/guess?day=\(edition.day)&card=0&ask=1",
            "https://www.bainluck.com/guess?day=\(edition.day)&card=16&ask=1",
            "https://www.bainluck.com/guess?day=\(edition.day)&card=13&ask=101",
            "https://www.bainluck.com/guess?day=\(edition.day)&card=01&ask=1",
            "https://www.bainluck.com/guess?day=\(edition.day)&card=4&ask=01",
            "https://www.bainluck.com/guess?day=%20\(edition.day)&card=4&ask=1",
            "https://www.bainluck.com/guess?day=\(edition.day)%20&card=4&ask=1",
            "https://www.bainluck.com/guess?day=\(edition.day)&card=%204&ask=1",
            "https://www.bainluck.com/guess?day=\(edition.day)&card=4%20&ask=1",
            "https://www.bainluck.com/guess?day=\(edition.day)&card=4&ask=%201",
            "https://www.bainluck.com/guess?day=\(edition.day)&card=4&ask=1%20",
            "https://www.bainluck.com/guess?day=\(edition.day)&card=4&ask=1%0A",
        ]
        for raw in rejectedURLStrings {
            let badURL = try XCTUnwrap(URL(string: raw), "Invalid test URL: \(raw)")
            XCTAssertTrue(coordinator.handleURL(badURL))
            XCTAssertNil(coordinator.pendingDailyFriendCardLink15273, "Must reject \(raw)")
        }

        let groupURL = try XCTUnwrap(URL(string: "https://www.bainluck.com/guess?group=crew15273&day=\(edition.day)"))
        XCTAssertTrue(coordinator.handleURL(groupURL))
        XCTAssertEqual(coordinator.activeDailyGameGroupCode, "crew15273")
        XCTAssertNil(coordinator.pendingDailyFriendCardLink15273, "Ordinary group link must remain unchanged")

        // Verify exact comparePicks parity with oneQuestion.ts for tap and slider cards.
        XCTAssertEqual(DailyFriendCardLink15273.comparePicks(mine: 1, friend: 1, right: 1), "You and your friend both got it.")
        XCTAssertEqual(DailyFriendCardLink15273.comparePicks(mine: 0, friend: 0, right: 1), "You and your friend both missed it.")
        XCTAssertEqual(DailyFriendCardLink15273.comparePicks(mine: 1, friend: 0, right: 1), "You got it. Your friend didn't.")
        XCTAssertEqual(DailyFriendCardLink15273.comparePicks(mine: 0, friend: 1, right: 1), "Your friend got this one.")
        XCTAssertEqual(DailyFriendCardLink15273.comparePicks(mine: 0, friend: 2, right: 1), "Neither of you got it.")
        XCTAssertEqual(DailyFriendCardLink15273.comparePicks(mine: 30, friend: 22, right: 26, isTap: false), "You and your friend were tied.")
        XCTAssertEqual(DailyFriendCardLink15273.comparePicks(mine: 30, friend: 90, right: 26, isTap: false), "You were closer.")
        XCTAssertEqual(DailyFriendCardLink15273.comparePicks(mine: 90, friend: 30, right: 26, isTap: false), "Your friend was closer.")
    }

    func testNativeFriendCardLinkDisplaysComparisonOnlyOnMatchingCardAndConsumesOnce() async throws {
        // 1. Later tap card (card 7, option index 3) displays comparison, stays visible on that reveal,
        //    and clears coordinator.pendingDailyFriendCardLink15273 so later visits do not re-show it.
        let laterTapEdition = try makeFifteenCardEditionWithLaterTap()
        let coordinator = NavigationCoordinator()
        coordinator.dailyGameEnabledForTabRouting = true
        let card7URL = try XCTUnwrap(URL(string: "https://www.bainluck.com/guess?day=\(laterTapEdition.day)&card=7&ask=3"))
        XCTAssertTrue(coordinator.handleURL(card7URL))
        let link7 = try XCTUnwrap(coordinator.pendingDailyFriendCardLink15273)
        XCTAssertEqual(link7, DailyFriendCardLink15273(day: laterTapEdition.day, cardNumber: 7, cardIndex: 6, ask: 3))

        let (defaults1, suite1) = makeDefaults("FriendCompareLaterTap")
        defer { defaults1.removePersistentDomain(forName: suite1) }
        let vm1 = DailyGameViewModel12619(tracker: DailyGameReturnPing12619(defaults: defaults1, deliveryAllowed: { false }), runClockLoop: false)
        vm1.seedForTesting(laterTapEdition, startAtIndex: 6, answers: [1, 1, 0, 1, 0, 50], phase: .playingCard, betCheckCompletedOnDevice: true)
        vm1.selectTapOption(2)
        vm1.lockInCurrentAnswer()
        let hostMatch = mount(
            NavigationStack {
                DailyGameView12619(
                    vm: vm1,
                    isSignedIn: false,
                    groupStore: DailyGameGroupStore12619(defaults: defaults1),
                    friendCardLink15273: coordinator.pendingDailyFriendCardLink15273,
                    onConsumeFriendCardLink15273: { coordinator.consumeDailyFriendCardLink15273($0) }
                )
            },
            size: .large,
            height: 1100
        )
        defer { hostMatch.tearDown() }
        let matched = await pumpUntil(hostMatch) {
            rectsById(in: hostMatch.host.view)["dailyGame12619.friendCardComparison"] != nil
                && coordinator.pendingDailyFriendCardLink15273 == nil
        }
        XCTAssertTrue(matched, "Card 7 reveal must show comparison and consume pending link")
        let matchText = DailyGameAXTreeCall227.collectScrollAwareStrings(in: hostMatch.host).joined(separator: " | ")
        XCTAssertTrue(matchText.contains("Friend said 85%. You got it. Your friend didn't."), "Got: \(matchText)")
        XCTAssertNil(coordinator.pendingDailyFriendCardLink15273, "Pending friend link must clear after rendering")

        // Remounting with the consumed coordinator link must NOT re-show the comparison on a later visit.
        let (defaultsRevisit, suiteRevisit) = makeDefaults("FriendCompareRevisit")
        defer { defaultsRevisit.removePersistentDomain(forName: suiteRevisit) }
        let vmRevisit = DailyGameViewModel12619(tracker: DailyGameReturnPing12619(defaults: defaultsRevisit, deliveryAllowed: { false }), runClockLoop: false)
        vmRevisit.seedForTesting(laterTapEdition, startAtIndex: 6, answers: [1, 1, 0, 1, 0, 50], phase: .playingCard, betCheckCompletedOnDevice: true)
        vmRevisit.selectTapOption(2)
        vmRevisit.lockInCurrentAnswer()
        let hostRevisit = mount(
            NavigationStack {
                DailyGameView12619(
                    vm: vmRevisit,
                    isSignedIn: false,
                    groupStore: DailyGameGroupStore12619(defaults: defaultsRevisit),
                    friendCardLink15273: coordinator.pendingDailyFriendCardLink15273
                )
            },
            size: .large,
            height: 1100
        )
        defer { hostRevisit.tearDown() }
        await hostRevisit.layout()
        XCTAssertNil(rectsById(in: hostRevisit.host.view)["dailyGame12619.friendCardComparison"], "Consumed link must not reappear on a later visit")

        // 2. Non-matching reveal on card 1 (index 0) must NOT show card 7's comparison or consume the link.
        XCTAssertTrue(coordinator.handleURL(card7URL))
        let (defaults2, suite2) = makeDefaults("FriendCompareOther")
        defer { defaults2.removePersistentDomain(forName: suite2) }
        let vm2 = DailyGameViewModel12619(tracker: DailyGameReturnPing12619(defaults: defaults2, deliveryAllowed: { false }), runClockLoop: false)
        vm2.seedForTesting(laterTapEdition, startAtIndex: 0, answers: [], phase: .playingCard, betCheckCompletedOnDevice: true)
        vm2.selectTapOption(1)
        vm2.lockInCurrentAnswer()
        let hostOther = mount(
            NavigationStack {
                DailyGameView12619(
                    vm: vm2,
                    isSignedIn: false,
                    groupStore: DailyGameGroupStore12619(defaults: defaults2),
                    friendCardLink15273: coordinator.pendingDailyFriendCardLink15273,
                    onConsumeFriendCardLink15273: { coordinator.consumeDailyFriendCardLink15273($0) }
                )
            },
            size: .large,
            height: 1100
        )
        defer { hostOther.tearDown() }
        await hostOther.layout()
        XCTAssertNil(rectsById(in: hostOther.host.view)["dailyGame12619.friendCardComparison"], "Card 7 link must not leak onto card 1 reveal")
        XCTAssertEqual(coordinator.pendingDailyFriendCardLink15273, link7, "Non-matching card must not consume pending link")

        // 3. Slider card (card 13, pick 90 vs player 30, answer 26) displays closer comparison and consumes link.
        let edition = try makeFifteenCardEdition()
        let sliderURL = try XCTUnwrap(URL(string: "https://www.bainluck.com/guess?day=\(edition.day)&card=13&ask=90"))
        XCTAssertTrue(coordinator.handleURL(sliderURL))
        XCTAssertEqual(
            coordinator.pendingDailyFriendCardLink15273,
            DailyFriendCardLink15273(day: edition.day, cardNumber: 13, cardIndex: 12, ask: 90)
        )
        let (defaults3, suite3) = makeDefaults("FriendCompareSlider")
        defer { defaults3.removePersistentDomain(forName: suite3) }
        let vm3 = DailyGameViewModel12619(tracker: DailyGameReturnPing12619(defaults: defaults3, deliveryAllowed: { false }), runClockLoop: false)
        vm3.seedForTesting(
            edition,
            startAtIndex: 12,
            answers: [1, 0, 0, 1, 0, 50, 84, 100, 4, 65 * 101 + 35, 50, 30],
            phase: .playingCard,
            betCheckCompletedOnDevice: true
        )
        vm3.updateSliderGuess(30)
        vm3.lockInCurrentAnswer()
        let hostSlider = mount(
            NavigationStack {
                DailyGameView12619(
                    vm: vm3,
                    isSignedIn: false,
                    groupStore: DailyGameGroupStore12619(defaults: defaults3),
                    friendCardLink15273: coordinator.pendingDailyFriendCardLink15273,
                    onConsumeFriendCardLink15273: { coordinator.consumeDailyFriendCardLink15273($0) }
                )
            },
            size: .large,
            height: 1100
        )
        defer { hostSlider.tearDown() }
        let sliderMatched = await pumpUntil(hostSlider) {
            rectsById(in: hostSlider.host.view)["dailyGame12619.friendCardComparison"] != nil
                && coordinator.pendingDailyFriendCardLink15273 == nil
        }
        XCTAssertTrue(sliderMatched, "Card 13 slider reveal must show comparison and consume pending link")
        let sliderText = DailyGameAXTreeCall227.collectScrollAwareStrings(in: hostSlider.host).joined(separator: " | ")
        XCTAssertTrue(sliderText.contains("Friend said 90%. You were closer."), "Got: \(sliderText)")
        XCTAssertNil(coordinator.pendingDailyFriendCardLink15273, "Pending slider friend link must clear after rendering")
        await hostSlider.layout(loops: 4)
        exportRenderIfRequested(host: hostSlider.host, filename: "call-sheet-15273-friend-slider-390.png", maxHeight: 844)
    }

    func testFreshRecipientFriendCardRoutesDirectlyAndPreservesOrdinaryAndSavedPlay() async throws {
        let laterTapEdition = try makeFifteenCardEditionWithLaterTap()
        let edition = try makeFifteenCardEdition()

        // 1. Fresh launch with valid tap card=7 link routes straight to card 7 without bet-check or intro,
        //    reveals friend comparison, consumes pending link once, and never fakes skipped answers.
        do {
            let coordinator = NavigationCoordinator()
            coordinator.dailyGameEnabledForTabRouting = true
            let card7URL = try XCTUnwrap(URL(string: "https://www.bainluck.com/guess?day=\(laterTapEdition.day)&card=7&ask=3"))
            XCTAssertTrue(coordinator.handleURL(card7URL))
            let link7 = try XCTUnwrap(coordinator.pendingDailyFriendCardLink15273)

            let (defaults, suite) = makeDefaults("Ruling914FreshTap7")
            defer { defaults.removePersistentDomain(forName: suite) }
            let tracker = DailyGameReturnPing12619(defaults: defaults, deliveryAllowed: { false })
            let vm = DailyGameViewModel12619(
                loader: { laterTapEdition },
                tracker: tracker,
                runClockLoop: false,
                todayDayPT: laterTapEdition.day
            )
            let hosted = mount(
                NavigationStack {
                    DailyGameView12619(
                        vm: vm,
                        isSignedIn: false,
                        groupStore: DailyGameGroupStore12619(defaults: defaults),
                        friendCardLink15273: coordinator.pendingDailyFriendCardLink15273,
                        onConsumeFriendCardLink15273: { coordinator.consumeDailyFriendCardLink15273($0) }
                    )
                },
                size: .large,
                height: 1100
            )
            defer { hosted.tearDown() }

            await vm.load(restoreSavedCompletion: true, expectedDayPT: laterTapEdition.day)
            let routed = await pumpUntil(hosted) {
                vm.phase == .playingCard && vm.currentIndex == 6
                    && rectsById(in: hosted.host.view)["dailyGame12619.friendCardHeader"] != nil
            }
            XCTAssertTrue(routed, "Fresh card=7 link must land directly on card 7 playingCard without bet-check")
            let playRects = rectsById(in: hosted.host.view)
            XCTAssertNil(playRects["dailyGame12619.betCheckCard"], "Bet-check gate must be skipped for friend link")
            XCTAssertNil(playRects["dailyGame.card1IntroBanner"], "Card 1 intro banner must be hidden")
            XCTAssertNotNil(playRects["dailyGame12619.friendCardHeader"])
            let playText = DailyGameAXTreeCall227.collectScrollAwareStrings(in: hosted.host).joined(separator: " | ")
            XCTAssertTrue(playText.contains(laterTapEdition.pack.cards[6].prompt), "First interactive card must be card 7: \(playText)")
            XCTAssertEqual(coordinator.pendingDailyFriendCardLink15273, link7, "Link must stay unconsumed until reveal")

            // Answer card 7 -> reveal shows friend comparison and consumes link once.
            vm.selectTapOption(2)
            vm.lockInCurrentAnswer()
            let revealed = await pumpUntil(hosted) {
                rectsById(in: hosted.host.view)["dailyGame12619.friendCardComparison"] != nil
                    && coordinator.pendingDailyFriendCardLink15273 == nil
            }
            XCTAssertTrue(revealed, "Card 7 reveal must show comparison and consume pending link")
            let revealText = DailyGameAXTreeCall227.collectScrollAwareStrings(in: hosted.host).joined(separator: " | ")
            XCTAssertTrue(revealText.contains("Friend said 85%. You got it. Your friend didn't."), "Got: \(revealText)")
            XCTAssertTrue(revealText.contains("Play today's Daily"), "Got: \(revealText)")
            XCTAssertTrue(vm.answers.isEmpty, "Standalone card 7 answer must not pad answers with fake nils")
            XCTAssertFalse(vm.isPlayedToday, "Standalone card 7 answer must not mark 5-card Easy milestone played")
            XCTAssertNil(tracker.loadInProgress(for: laterTapEdition.pack, expectedPackVersion: laterTapEdition.packVersion))

            // Advancing after reveal returns cleanly to normal Daily start without re-routing to card 7.
            vm.advanceAfterReveal()
            XCTAssertNil(vm.activeFriendCardTargetIndex15273)
            XCTAssertEqual(vm.currentIndex, 0)
            XCTAssertEqual(vm.phase, .betCheckGate)
            XCTAssertFalse(vm.routeToFriendCardIfEligible15273(link7), "Handled link must not re-route in same session")
        }

        // 2. Fresh launch with valid .chance slider card=13 link routes straight to card 13 slider.
        do {
            let coordinator = NavigationCoordinator()
            coordinator.dailyGameEnabledForTabRouting = true
            let card13URL = try XCTUnwrap(URL(string: "https://www.bainluck.com/guess?day=\(edition.day)&card=13&ask=90"))
            XCTAssertTrue(coordinator.handleURL(card13URL))
            let link13 = try XCTUnwrap(coordinator.pendingDailyFriendCardLink15273)

            let (defaults, suite) = makeDefaults("Ruling914FreshSlider13")
            defer { defaults.removePersistentDomain(forName: suite) }
            let tracker = DailyGameReturnPing12619(defaults: defaults, deliveryAllowed: { false })
            let vm = DailyGameViewModel12619(
                loader: { edition },
                tracker: tracker,
                runClockLoop: false,
                todayDayPT: edition.day
            )
            let hosted = mount(
                NavigationStack {
                    DailyGameView12619(
                        vm: vm,
                        isSignedIn: false,
                        groupStore: DailyGameGroupStore12619(defaults: defaults),
                        friendCardLink15273: coordinator.pendingDailyFriendCardLink15273,
                        onConsumeFriendCardLink15273: { coordinator.consumeDailyFriendCardLink15273($0) }
                    )
                },
                size: .large,
                height: 1100
            )
            defer { hosted.tearDown() }

            await vm.load(restoreSavedCompletion: true, expectedDayPT: edition.day)
            let routed = await pumpUntil(hosted) {
                vm.phase == .playingCard && vm.currentIndex == 12
                    && rectsById(in: hosted.host.view)["dailyGame12619.chanceSlider"] != nil
            }
            XCTAssertTrue(routed, "Fresh card=13 link must land directly on card 13 slider without bet-check")
            XCTAssertNil(rectsById(in: hosted.host.view)["dailyGame12619.betCheckCard"])
            XCTAssertEqual(coordinator.pendingDailyFriendCardLink15273, link13, "Link must stay unconsumed until reveal")

            vm.updateSliderGuess(30)
            vm.lockInCurrentAnswer()
            let revealed = await pumpUntil(hosted) {
                rectsById(in: hosted.host.view)["dailyGame12619.friendCardComparison"] != nil
                    && coordinator.pendingDailyFriendCardLink15273 == nil
            }
            XCTAssertTrue(revealed, "Card 13 reveal must show comparison and consume pending link")
            let revealText = DailyGameAXTreeCall227.collectScrollAwareStrings(in: hosted.host).joined(separator: " | ")
            XCTAssertTrue(revealText.contains("Friend said 90%. You were closer."), "Got: \(revealText)")
            XCTAssertTrue(vm.answers.isEmpty)
            XCTAssertFalse(vm.isPlayedToday)
            XCTAssertNil(tracker.loadInProgress(for: edition.pack, expectedPackVersion: edition.packVersion))

            vm.advanceAfterReveal()
            XCTAssertNil(vm.activeFriendCardTargetIndex15273)
            XCTAssertEqual(vm.currentIndex, 0)
            XCTAssertEqual(vm.phase, .betCheckGate)
        }

        // 3. Card 1 friend link skips bet-check and hides intro banner, keeps answers[0], and advances to card 2.
        do {
            let coordinator = NavigationCoordinator()
            coordinator.dailyGameEnabledForTabRouting = true
            let card1URL = try XCTUnwrap(URL(string: "https://www.bainluck.com/guess?day=\(edition.day)&card=1&ask=1"))
            XCTAssertTrue(coordinator.handleURL(card1URL))
            let (defaults, suite) = makeDefaults("Ruling914FreshCard1")
            defer { defaults.removePersistentDomain(forName: suite) }
            let vm = DailyGameViewModel12619(
                loader: { edition },
                tracker: DailyGameReturnPing12619(defaults: defaults, deliveryAllowed: { false }),
                runClockLoop: false,
                todayDayPT: edition.day
            )
            await vm.load(restoreSavedCompletion: true, expectedDayPT: edition.day)
            XCTAssertEqual(vm.phase, .betCheckGate)
            XCTAssertTrue(vm.routeToFriendCardIfEligible15273(coordinator.pendingDailyFriendCardLink15273))
            XCTAssertEqual(vm.phase, .playingCard)
            XCTAssertEqual(vm.currentIndex, 0)
            XCTAssertTrue(vm.isOnStandaloneFriendCard15273)
            XCTAssertFalse(vm.isOnLaterStandaloneFriendCard15273)
            vm.selectTapOption(0)
            vm.lockInCurrentAnswer()
            XCTAssertEqual(vm.answers, [0])
            vm.advanceAfterReveal()
            XCTAssertNil(vm.activeFriendCardTargetIndex15273)
            XCTAssertEqual(vm.currentIndex, 1)
            XCTAssertEqual(vm.phase, .playingCard)
        }

        // 4. Saved in-progress play, saved completion, and ordinary links remain preserved.
        do {
            let link7 = DailyFriendCardLink15273(day: laterTapEdition.day, cardNumber: 7, cardIndex: 6, ask: 3)
            let (defaults, suite) = makeDefaults("Ruling914PreservedPlay")
            defer { defaults.removePersistentDomain(forName: suite) }
            let tracker = DailyGameReturnPing12619(defaults: defaults, deliveryAllowed: { false })

            let vmInProgress = DailyGameViewModel12619(tracker: tracker, runClockLoop: false)
            vmInProgress.seedForTesting(laterTapEdition, startAtIndex: 2, answers: [1, 0], phase: .playingCard, betCheckCompletedOnDevice: true)
            XCTAssertFalse(vmInProgress.routeToFriendCardIfEligible15273(link7))
            XCTAssertEqual(vmInProgress.currentIndex, 2)
            XCTAssertEqual(vmInProgress.answers, [1, 0])

            let vmFinished = DailyGameViewModel12619(tracker: tracker, runClockLoop: false)
            vmFinished.seedForTesting(laterTapEdition, startAtIndex: 14, answers: Array(repeating: 0, count: 15), phase: .finished, betCheckCompletedOnDevice: true)
            XCTAssertFalse(vmFinished.routeToFriendCardIfEligible15273(link7))
            XCTAssertEqual(vmFinished.phase, .finished)

            let vmOrdinary = DailyGameViewModel12619(
                loader: { laterTapEdition },
                tracker: tracker,
                runClockLoop: false,
                todayDayPT: laterTapEdition.day
            )
            await vmOrdinary.load(restoreSavedCompletion: true, expectedDayPT: laterTapEdition.day)
            XCTAssertFalse(vmOrdinary.routeToFriendCardIfEligible15273(nil))
            XCTAssertEqual(vmOrdinary.phase, .betCheckGate)
        }
    }

    private struct CoordinatedDailyHost15273: View {
        @ObservedObject var vm: DailyGameViewModel12619
        @ObservedObject var coordinator: NavigationCoordinator
        let groupStore: DailyGameGroupStore12619

        var body: some View {
            NavigationStack {
                DailyGameView12619(
                    vm: vm,
                    isSignedIn: false,
                    groupStore: groupStore,
                    friendCardLink15273: coordinator.pendingDailyFriendCardLink15273,
                    onConsumeFriendCardLink15273: { coordinator.consumeDailyFriendCardLink15273($0) }
                )
            }
        }
    }

    func testSuccessiveIncomingLinksRetargetOnOneSurvivingViewModelInstance() async throws {
        let edition = try makeFifteenCardEditionWithLaterTap()
        let card7URL = try XCTUnwrap(URL(string: "https://www.bainluck.com/guess?day=\(edition.day)&card=7&ask=3"))
        let card13URL = try XCTUnwrap(URL(string: "https://www.bainluck.com/guess?day=\(edition.day)&card=13&ask=90"))
        let ordinaryURL = try XCTUnwrap(URL(string: "https://www.bainluck.com/guess"))

        // 1. card=7 (tap) -> card=13 (slider) before answering on ONE surviving VM instance.
        do {
            let coordinator = NavigationCoordinator()
            coordinator.dailyGameEnabledForTabRouting = true
            XCTAssertTrue(coordinator.handleURL(card7URL))

            let (defaults, suite) = makeDefaults("Retarget7to13")
            defer { defaults.removePersistentDomain(forName: suite) }
            let tracker = DailyGameReturnPing12619(defaults: defaults, deliveryAllowed: { false })
            let vm = DailyGameViewModel12619(
                loader: { edition },
                tracker: tracker,
                runClockLoop: false,
                todayDayPT: edition.day
            )
            let hosted = mount(
                CoordinatedDailyHost15273(
                    vm: vm,
                    coordinator: coordinator,
                    groupStore: DailyGameGroupStore12619(defaults: defaults)
                ),
                size: .large,
                height: 1100
            )
            defer { hosted.tearDown() }

            await vm.load(restoreSavedCompletion: true, expectedDayPT: edition.day)
            let onCard7 = await pumpUntil(hosted) {
                vm.phase == .playingCard && vm.currentIndex == 6
                    && rectsById(in: hosted.host.view)["dailyGame12619.friendCardHeader"] != nil
            }
            XCTAssertTrue(onCard7, "First link must land on card 7")

            // Open second valid link (card=13 slider, ask=90) BEFORE answering card 7.
            XCTAssertTrue(coordinator.handleURL(card13URL))
            let onCard13 = await pumpUntil(hosted) {
                vm.phase == .playingCard && vm.currentIndex == 12
                    && rectsById(in: hosted.host.view)["dailyGame12619.chanceSlider"] != nil
            }
            XCTAssertTrue(onCard13, "Second link must retarget surviving VM straight to card 13 slider")
            XCTAssertEqual(vm.activeFriendCardTargetIndex15273, 12)
            XCTAssertEqual(vm.draftGuess, 50, "Slider draft must reset to default 50 on retarget")

            vm.updateSliderGuess(30)
            vm.lockInCurrentAnswer()
            let revealed13 = await pumpUntil(hosted) {
                rectsById(in: hosted.host.view)["dailyGame12619.friendCardComparison"] != nil
                    && coordinator.pendingDailyFriendCardLink15273 == nil
            }
            XCTAssertTrue(revealed13, "Card 13 reveal must show comparison and consume pending link")
            let text13 = DailyGameAXTreeCall227.collectScrollAwareStrings(in: hosted.host).joined(separator: " | ")
            XCTAssertTrue(text13.contains("Friend said 90%. You were closer."), "Got: \(text13)")
            XCTAssertTrue(vm.answers.isEmpty)
            XCTAssertFalse(vm.isPlayedToday)

            // Advancing returns cleanly to card 1 start with no leftover target.
            vm.advanceAfterReveal()
            XCTAssertNil(vm.activeFriendCardTargetIndex15273)
            XCTAssertEqual(vm.currentIndex, 0)
            XCTAssertEqual(vm.phase, .betCheckGate)
        }

        // 2. card=13 (slider) -> card=7 (tap) -> card=13 (slider) -> card=7 (tap) before answering.
        do {
            let coordinator = NavigationCoordinator()
            coordinator.dailyGameEnabledForTabRouting = true
            XCTAssertTrue(coordinator.handleURL(card13URL))

            let (defaults, suite) = makeDefaults("Retarget13to7")
            defer { defaults.removePersistentDomain(forName: suite) }
            let tracker = DailyGameReturnPing12619(defaults: defaults, deliveryAllowed: { false })
            let vm = DailyGameViewModel12619(
                loader: { edition },
                tracker: tracker,
                runClockLoop: false,
                todayDayPT: edition.day
            )
            let hosted = mount(
                CoordinatedDailyHost15273(
                    vm: vm,
                    coordinator: coordinator,
                    groupStore: DailyGameGroupStore12619(defaults: defaults)
                ),
                size: .large,
                height: 1100
            )
            defer { hosted.tearDown() }

            await vm.load(restoreSavedCompletion: true, expectedDayPT: edition.day)
            let onCard13 = await pumpUntil(hosted) {
                vm.phase == .playingCard && vm.currentIndex == 12
            }
            XCTAssertTrue(onCard13, "First link must land on card 13")

            XCTAssertTrue(coordinator.handleURL(card7URL))
            let onCard7 = await pumpUntil(hosted) {
                vm.phase == .playingCard && vm.currentIndex == 6
                    && rectsById(in: hosted.host.view)["dailyGame12619.chanceSlider"] == nil
            }
            XCTAssertTrue(onCard7, "Second link must retarget surviving VM from card 13 to card 7 tap")
            XCTAssertNil(vm.draftGuess, "Tap draft must reset to nil on retarget")

            // Reopen card 13 again before answering, then switch back to card 7 and answer it.
            XCTAssertTrue(coordinator.handleURL(card13URL))
            let backToCard13 = await pumpUntil(hosted) { vm.phase == .playingCard && vm.currentIndex == 12 }
            XCTAssertTrue(backToCard13)
            XCTAssertTrue(coordinator.handleURL(card7URL))
            let backToCard7 = await pumpUntil(hosted) { vm.phase == .playingCard && vm.currentIndex == 6 }
            XCTAssertTrue(backToCard7)

            vm.selectTapOption(2)
            vm.lockInCurrentAnswer()
            let revealed7 = await pumpUntil(hosted) {
                rectsById(in: hosted.host.view)["dailyGame12619.friendCardComparison"] != nil
                    && coordinator.pendingDailyFriendCardLink15273 == nil
            }
            XCTAssertTrue(revealed7, "Card 7 reveal must show comparison and consume pending link")
            let text7 = DailyGameAXTreeCall227.collectScrollAwareStrings(in: hosted.host).joined(separator: " | ")
            XCTAssertTrue(text7.contains("Friend said 85%. You got it. Your friend didn't."), "Got: \(text7)")
            XCTAssertTrue(vm.answers.isEmpty)
            XCTAssertFalse(vm.isPlayedToday)
        }

        // 3. Unanswered standalone card=7 -> ordinary Daily link returns cleanly to normal card-1 start.
        do {
            let coordinator = NavigationCoordinator()
            coordinator.dailyGameEnabledForTabRouting = true
            XCTAssertTrue(coordinator.handleURL(card7URL))

            let (defaults, suite) = makeDefaults("Retarget7toOrdinary")
            defer { defaults.removePersistentDomain(forName: suite) }
            let tracker = DailyGameReturnPing12619(defaults: defaults, deliveryAllowed: { false })
            let vm = DailyGameViewModel12619(
                loader: { edition },
                tracker: tracker,
                runClockLoop: false,
                todayDayPT: edition.day
            )
            let hosted = mount(
                CoordinatedDailyHost15273(
                    vm: vm,
                    coordinator: coordinator,
                    groupStore: DailyGameGroupStore12619(defaults: defaults)
                ),
                size: .large,
                height: 1100
            )
            defer { hosted.tearDown() }

            await vm.load(restoreSavedCompletion: true, expectedDayPT: edition.day)
            let initiallyOnCard7 = await pumpUntil(hosted) { vm.phase == .playingCard && vm.currentIndex == 6 }
            XCTAssertTrue(initiallyOnCard7)

            XCTAssertTrue(coordinator.handleURL(ordinaryURL))
            XCTAssertNil(coordinator.pendingDailyFriendCardLink15273)
            let backToStart = await pumpUntil(hosted) {
                vm.activeFriendCardTargetIndex15273 == nil
                    && vm.currentIndex == 0
                    && vm.phase == .betCheckGate
            }
            XCTAssertTrue(backToStart, "Ordinary link before answering standalone card 7 must return to normal start")
            XCTAssertNotNil(rectsById(in: hosted.host.view)["dailyGame12619.betCheckCard"])
        }

        // 4. Saved in-progress and finished runs remain protected from successive friend or ordinary links.
        do {
            let link7 = DailyFriendCardLink15273(day: edition.day, cardNumber: 7, cardIndex: 6, ask: 3)
            let link13 = DailyFriendCardLink15273(day: edition.day, cardNumber: 13, cardIndex: 12, ask: 90)
            let (defaults, suite) = makeDefaults("RetargetSavedProtection")
            defer { defaults.removePersistentDomain(forName: suite) }
            let tracker = DailyGameReturnPing12619(defaults: defaults, deliveryAllowed: { false })

            let vmInProgress = DailyGameViewModel12619(tracker: tracker, runClockLoop: false)
            vmInProgress.seedForTesting(edition, startAtIndex: 2, answers: [1, 0], phase: .playingCard, betCheckCompletedOnDevice: true)
            XCTAssertFalse(vmInProgress.routeToFriendCardIfEligible15273(link7))
            XCTAssertFalse(vmInProgress.routeToFriendCardIfEligible15273(link13))
            XCTAssertFalse(vmInProgress.routeToFriendCardIfEligible15273(nil))
            XCTAssertEqual(vmInProgress.currentIndex, 2)
            XCTAssertEqual(vmInProgress.answers, [1, 0])

            let vmFinished = DailyGameViewModel12619(tracker: tracker, runClockLoop: false)
            vmFinished.seedForTesting(edition, startAtIndex: 14, answers: Array(repeating: 0, count: 15), phase: .finished, betCheckCompletedOnDevice: true)
            XCTAssertFalse(vmFinished.routeToFriendCardIfEligible15273(link7))
            XCTAssertFalse(vmFinished.routeToFriendCardIfEligible15273(link13))
            XCTAssertFalse(vmFinished.routeToFriendCardIfEligible15273(nil))
            XCTAssertEqual(vmFinished.phase, .finished)
        }
    }

    func testPlayTabHostBackFromFriendCardThenGroupInviteResetsToNormalGroupStart() async throws {
        let edition = try makeFifteenCardEditionWithLaterTap()
        let card7URL = try XCTUnwrap(URL(string: "https://www.bainluck.com/guess?day=\(edition.day)&card=7&ask=3"))
        let card13URL = try XCTUnwrap(URL(string: "https://www.bainluck.com/guess?day=\(edition.day)&card=13&ask=90"))
        let groupURL = try XCTUnwrap(URL(string: "https://www.bainluck.com/guess?group=crew15273&day=\(edition.day)"))

        // 1. Fresh guest (bet-check due): Play tab host opens card=7 tap -> Back to Play -> group invite
        //    must reset abandoned standalone card 7 to normal group bet-check start (and Card 1 after bet-check).
        do {
            let coordinator = NavigationCoordinator()
            coordinator.dailyGameEnabledForTabRouting = true
            let auth = AuthManager()
            XCTAssertTrue(coordinator.handleURL(card7URL))

            let (defaults, suite) = makeDefaults("TabHostBackGroupTap7")
            defer { defaults.removePersistentDomain(forName: suite) }
            let tracker = DailyGameReturnPing12619(defaults: defaults, deliveryAllowed: { false })
            let vm = DailyGameViewModel12619(
                loader: { edition },
                tracker: tracker,
                runClockLoop: false,
                todayDayPT: edition.day
            )
            let hosted = mount(
                DailyGameTabHost12619(
                    vm: vm,
                    initialNotificationAuthorizationStatus: .notDetermined,
                    notificationAuthStatusReader: { .notDetermined }
                )
                .environmentObject(auth)
                .environmentObject(coordinator),
                size: .large,
                height: 1100
            )
            defer { hosted.tearDown() }

            let onCard7 = await pumpUntil(hosted) {
                vm.phase == .playingCard && vm.currentIndex == 6
                    && rectsById(in: hosted.host.view)["dailyGame12619.friendCardHeader"] != nil
            }
            XCTAssertTrue(onCard7, "Play tab host must land directly on standalone card 7")

            // Tap Back to Play tab before answering -> clears abandoned standalone target and pending link.
            coordinator.playDoorPath = []
            await hosted.layout(loops: 4)
            XCTAssertNil(vm.activeFriendCardTargetIndex15273)
            XCTAssertNil(coordinator.pendingDailyFriendCardLink15273)

            // Open same-day group invitation link -> must reset to normal group start with bet-check due.
            XCTAssertTrue(coordinator.handleURL(groupURL))
            XCTAssertEqual(coordinator.activeDailyGameGroupCode, "crew15273")
            XCTAssertNil(coordinator.pendingDailyFriendCardLink15273)

            let resetToGroupBetCheck = await pumpUntil(hosted) {
                vm.activeFriendCardTargetIndex15273 == nil
                    && vm.currentIndex == 0
                    && vm.phase == .betCheckGate
                    && rectsById(in: hosted.host.view)["dailyGame12619.betCheckCard"] != nil
            }
            XCTAssertTrue(resetToGroupBetCheck, "Group invite after Back from card 7 must reset to normal group bet-check start")
            XCTAssertNil(rectsById(in: hosted.host.view)["dailyGame12619.friendCardHeader"])

            // Answering bet-check proceeds to Card 1 (not abandoned card 7).
            vm.selectBetCheck(.no)
            XCTAssertEqual(vm.phase, .playingCard)
            XCTAssertEqual(vm.currentIndex, 0)
            XCTAssertNil(vm.activeFriendCardTargetIndex15273)
        }

        // 2. Guest who already answered bet-check: card=13 slider -> Back to Play -> group invite
        //    must reset abandoned standalone card 13 directly to normal Card 1 (not card 13 slider).
        do {
            let coordinator = NavigationCoordinator()
            coordinator.dailyGameEnabledForTabRouting = true
            let auth = AuthManager()
            XCTAssertTrue(coordinator.handleURL(card13URL))

            let (defaults, suite) = makeDefaults("TabHostBackGroupSlider13")
            defer { defaults.removePersistentDomain(forName: suite) }
            let tracker = DailyGameReturnPing12619(defaults: defaults, deliveryAllowed: { false })
            tracker.recordBetCheckAnswered()
            let vm = DailyGameViewModel12619(
                loader: { edition },
                tracker: tracker,
                runClockLoop: false,
                todayDayPT: edition.day
            )
            let hosted = mount(
                DailyGameTabHost12619(
                    vm: vm,
                    initialNotificationAuthorizationStatus: .notDetermined,
                    notificationAuthStatusReader: { .notDetermined }
                )
                .environmentObject(auth)
                .environmentObject(coordinator),
                size: .large,
                height: 1100
            )
            defer { hosted.tearDown() }

            let onCard13 = await pumpUntil(hosted) {
                vm.phase == .playingCard && vm.currentIndex == 12
                    && rectsById(in: hosted.host.view)["dailyGame12619.chanceSlider"] != nil
            }
            XCTAssertTrue(onCard13, "Play tab host must land directly on standalone card 13 slider")

            coordinator.playDoorPath = []
            await hosted.layout(loops: 4)
            XCTAssertNil(vm.activeFriendCardTargetIndex15273)
            XCTAssertNil(coordinator.pendingDailyFriendCardLink15273)

            XCTAssertTrue(coordinator.handleURL(groupURL))
            let resetToCard1 = await pumpUntil(hosted) {
                vm.activeFriendCardTargetIndex15273 == nil
                    && vm.currentIndex == 0
                    && vm.phase == .playingCard
                    && rectsById(in: hosted.host.view)["dailyGame12619.chanceSlider"] == nil
            }
            XCTAssertTrue(resetToCard1, "Group invite after Back from card 13 must reset to normal Card 1")
            XCTAssertNil(rectsById(in: hosted.host.view)["dailyGame12619.friendCardHeader"])
        }

        // 3. Saved in-progress run through Play tab host stays intact on group invitation.
        do {
            let coordinator = NavigationCoordinator()
            coordinator.dailyGameEnabledForTabRouting = true
            let auth = AuthManager()

            let (defaults, suite) = makeDefaults("TabHostGroupPreservesSaved")
            defer { defaults.removePersistentDomain(forName: suite) }
            let tracker = DailyGameReturnPing12619(defaults: defaults, deliveryAllowed: { false })
            tracker.recordBetCheckAnswered()
            let vm = DailyGameViewModel12619(
                loader: { edition },
                tracker: tracker,
                runClockLoop: false,
                todayDayPT: edition.day
            )
            vm.seedForTesting(edition, startAtIndex: 2, answers: [1, 0], phase: .playingCard, betCheckCompletedOnDevice: true)
            XCTAssertTrue(coordinator.handleURL(groupURL))

            let hosted = mount(
                DailyGameTabHost12619(
                    vm: vm,
                    initialNotificationAuthorizationStatus: .notDetermined,
                    notificationAuthStatusReader: { .notDetermined }
                )
                .environmentObject(auth)
                .environmentObject(coordinator),
                size: .large,
                height: 1100
            )
            defer { hosted.tearDown() }
            await hosted.layout(loops: 6)
            XCTAssertEqual(vm.currentIndex, 2, "Group invite must never discard saved in-progress answers")
            XCTAssertEqual(vm.answers, [1, 0])
            XCTAssertEqual(vm.phase, .playingCard)
        }
    }

    func testPlayTabHostBackFromTodayFriendCardThenYesterdayOrIneligibleLinkResetsToNormalStart() async throws {
        let edition = try makeFifteenCardEditionWithLaterTap()
        let yesterday = "2026-12-19"
        XCTAssertNotEqual(yesterday, edition.day)
        let todayCard7URL = try XCTUnwrap(URL(string: "https://www.bainluck.com/guess?day=\(edition.day)&card=7&ask=3"))
        let todayCard13URL = try XCTUnwrap(URL(string: "https://www.bainluck.com/guess?day=\(edition.day)&card=13&ask=90"))
        let yesterdayCard13URL = try XCTUnwrap(URL(string: "https://www.bainluck.com/guess?day=\(yesterday)&card=13&ask=90"))
        let yesterdayCard7URL = try XCTUnwrap(URL(string: "https://www.bainluck.com/guess?day=\(yesterday)&card=7&ask=3"))
        let unsupportedCard9URL = try XCTUnwrap(URL(string: "https://www.bainluck.com/guess?day=\(edition.day)&card=9&ask=4"))

        // 1. Fresh guest (bet-check due): today card=7 tap -> Back -> yesterday card=13 slider
        //    must reset abandoned standalone card 7 to normal bet-check start (then Card 1, zero comparison).
        do {
            let coordinator = NavigationCoordinator()
            coordinator.dailyGameEnabledForTabRouting = true
            let auth = AuthManager()
            XCTAssertTrue(coordinator.handleURL(todayCard7URL))

            let (defaults, suite) = makeDefaults("TabHostYesterdayAfterTap7")
            defer { defaults.removePersistentDomain(forName: suite) }
            let tracker = DailyGameReturnPing12619(defaults: defaults, deliveryAllowed: { false })
            let vm = DailyGameViewModel12619(
                loader: { edition },
                tracker: tracker,
                runClockLoop: false,
                todayDayPT: edition.day
            )
            let hosted = mount(
                DailyGameTabHost12619(
                    vm: vm,
                    initialNotificationAuthorizationStatus: .notDetermined,
                    notificationAuthStatusReader: { .notDetermined }
                )
                .environmentObject(auth)
                .environmentObject(coordinator),
                size: .large,
                height: 1100
            )
            defer { hosted.tearDown() }

            let onCard7 = await pumpUntil(hosted) {
                vm.phase == .playingCard && vm.currentIndex == 6
                    && rectsById(in: hosted.host.view)["dailyGame12619.friendCardHeader"] != nil
            }
            XCTAssertTrue(onCard7, "Play tab host must land directly on today's standalone card 7")

            coordinator.playDoorPath = []
            await hosted.layout(loops: 4)
            XCTAssertNil(vm.activeFriendCardTargetIndex15273)
            XCTAssertNil(coordinator.pendingDailyFriendCardLink15273)

            XCTAssertTrue(coordinator.handleURL(yesterdayCard13URL))
            XCTAssertEqual(coordinator.pendingDailyFriendCardLink15273?.day, yesterday)

            let resetToBetCheck = await pumpUntil(hosted) {
                vm.activeFriendCardTargetIndex15273 == nil
                    && vm.currentIndex == 0
                    && vm.phase == .betCheckGate
                    && rectsById(in: hosted.host.view)["dailyGame12619.betCheckCard"] != nil
            }
            XCTAssertTrue(resetToBetCheck, "Yesterday's card=13 link after Back from today's card 7 must reset to normal bet-check start")
            XCTAssertNil(rectsById(in: hosted.host.view)["dailyGame12619.friendCardHeader"])

            vm.selectBetCheck(.no)
            XCTAssertEqual(vm.phase, .playingCard)
            XCTAssertEqual(vm.currentIndex, 0)
            vm.selectTapOption(0)
            vm.lockInCurrentAnswer()
            await hosted.layout(loops: 4)
            XCTAssertNil(rectsById(in: hosted.host.view)["dailyGame12619.friendCardComparison"], "Wrong-day link must not show a comparison on Card 1")
        }

        // 2. Bet-check already answered: today card=13 slider -> Back -> yesterday card=7 tap
        //    must reset abandoned standalone card 13 directly to normal Card 1 (no slider, no comparison).
        do {
            let coordinator = NavigationCoordinator()
            coordinator.dailyGameEnabledForTabRouting = true
            let auth = AuthManager()
            XCTAssertTrue(coordinator.handleURL(todayCard13URL))

            let (defaults, suite) = makeDefaults("TabHostYesterdayAfterSlider13")
            defer { defaults.removePersistentDomain(forName: suite) }
            let tracker = DailyGameReturnPing12619(defaults: defaults, deliveryAllowed: { false })
            tracker.recordBetCheckAnswered()
            let vm = DailyGameViewModel12619(
                loader: { edition },
                tracker: tracker,
                runClockLoop: false,
                todayDayPT: edition.day
            )
            let hosted = mount(
                DailyGameTabHost12619(
                    vm: vm,
                    initialNotificationAuthorizationStatus: .notDetermined,
                    notificationAuthStatusReader: { .notDetermined }
                )
                .environmentObject(auth)
                .environmentObject(coordinator),
                size: .large,
                height: 1100
            )
            defer { hosted.tearDown() }

            let onCard13 = await pumpUntil(hosted) {
                vm.phase == .playingCard && vm.currentIndex == 12
                    && rectsById(in: hosted.host.view)["dailyGame12619.chanceSlider"] != nil
            }
            XCTAssertTrue(onCard13, "Play tab host must land directly on today's standalone card 13 slider")

            coordinator.playDoorPath = []
            await hosted.layout(loops: 4)
            XCTAssertNil(vm.activeFriendCardTargetIndex15273)
            XCTAssertNil(coordinator.pendingDailyFriendCardLink15273)

            XCTAssertTrue(coordinator.handleURL(yesterdayCard7URL))
            let resetToCard1 = await pumpUntil(hosted) {
                vm.activeFriendCardTargetIndex15273 == nil
                    && vm.currentIndex == 0
                    && vm.phase == .playingCard
                    && rectsById(in: hosted.host.view)["dailyGame12619.chanceSlider"] == nil
            }
            XCTAssertTrue(resetToCard1, "Yesterday's card=7 link after Back from today's card 13 must reset to normal Card 1")
            XCTAssertNil(rectsById(in: hosted.host.view)["dailyGame12619.friendCardHeader"])

            vm.selectTapOption(0)
            vm.lockInCurrentAnswer()
            await hosted.layout(loops: 4)
            XCTAssertNil(rectsById(in: hosted.host.view)["dailyGame12619.friendCardComparison"], "Wrong-day link must not show a comparison on Card 1")
        }

        // 3. Unsupported card kind (e.g. card=9 .count) arriving while on unanswered standalone card 7
        //    also resets cleanly to normal Card 1 start, while saved play stays untouched.
        do {
            let coordinator = NavigationCoordinator()
            coordinator.dailyGameEnabledForTabRouting = true
            let auth = AuthManager()
            XCTAssertTrue(coordinator.handleURL(todayCard7URL))

            let (defaults, suite) = makeDefaults("TabHostUnsupportedAfterTap7")
            defer { defaults.removePersistentDomain(forName: suite) }
            let tracker = DailyGameReturnPing12619(defaults: defaults, deliveryAllowed: { false })
            tracker.recordBetCheckAnswered()
            let vm = DailyGameViewModel12619(
                loader: { edition },
                tracker: tracker,
                runClockLoop: false,
                todayDayPT: edition.day
            )
            let hosted = mount(
                DailyGameTabHost12619(
                    vm: vm,
                    initialNotificationAuthorizationStatus: .notDetermined,
                    notificationAuthStatusReader: { .notDetermined }
                )
                .environmentObject(auth)
                .environmentObject(coordinator),
                size: .large,
                height: 1100
            )
            defer { hosted.tearDown() }

            let onCard7 = await pumpUntil(hosted) { vm.phase == .playingCard && vm.currentIndex == 6 }
            XCTAssertTrue(onCard7)
            coordinator.playDoorPath = []
            await hosted.layout(loops: 4)

            XCTAssertTrue(coordinator.handleURL(unsupportedCard9URL))
            let resetToCard1 = await pumpUntil(hosted) {
                vm.activeFriendCardTargetIndex15273 == nil
                    && vm.currentIndex == 0
                    && vm.phase == .playingCard
            }
            XCTAssertTrue(resetToCard1, "Unsupported card link after Back from standalone card 7 must reset to normal Card 1")

            // Saved in-progress and finished runs remain protected from wrong-day links.
            let yesterdayLink = DailyFriendCardLink15273(day: yesterday, cardNumber: 13, cardIndex: 12, ask: 90)
            let vmInProgress = DailyGameViewModel12619(tracker: tracker, runClockLoop: false)
            vmInProgress.seedForTesting(edition, startAtIndex: 2, answers: [1, 0], phase: .playingCard, betCheckCompletedOnDevice: true)
            XCTAssertFalse(vmInProgress.routeToFriendCardIfEligible15273(yesterdayLink))
            XCTAssertEqual(vmInProgress.currentIndex, 2)
            XCTAssertEqual(vmInProgress.answers, [1, 0])

            let vmFinished = DailyGameViewModel12619(tracker: tracker, runClockLoop: false)
            vmFinished.seedForTesting(edition, startAtIndex: 14, answers: Array(repeating: 0, count: 15), phase: .finished, betCheckCompletedOnDevice: true)
            XCTAssertFalse(vmFinished.routeToFriendCardIfEligible15273(yesterdayLink))
            XCTAssertEqual(vmFinished.phase, .finished)
        }
    }

    func testPlayTabHostBackThenPlayTodaysGameInlineAndPinnedOpensNormalDaily() async throws {
        let edition = try makeFifteenCardEditionWithLaterTap()
        let card7URL = try XCTUnwrap(URL(string: "https://www.bainluck.com/guess?day=\(edition.day)&card=7&ask=3"))
        let card13URL = try XCTUnwrap(URL(string: "https://www.bainluck.com/guess?day=\(edition.day)&card=13&ask=90"))

        // 1. Inline "Play today's game" (tall viewport): card=7 tap (opening prompt due) -> Back -> tap button
        //    clears abandoned friend link and opens normal opening prompt (and Card 1 after answering prompt).
        do {
            let coordinator = NavigationCoordinator()
            coordinator.dailyGameEnabledForTabRouting = true
            let auth = AuthManager()
            XCTAssertTrue(coordinator.handleURL(card7URL))
            let link7 = try XCTUnwrap(coordinator.pendingDailyFriendCardLink15273)

            let (defaults, suite) = makeDefaults("DoorInlineAfterTap7")
            defer { defaults.removePersistentDomain(forName: suite) }
            let tracker = DailyGameReturnPing12619(defaults: defaults, deliveryAllowed: { false })
            let vm = DailyGameViewModel12619(
                loader: { edition },
                tracker: tracker,
                runClockLoop: false,
                todayDayPT: edition.day
            )
            let hosted = mount(
                DailyGameTabHost12619(
                    vm: vm,
                    initialNotificationAuthorizationStatus: .notDetermined,
                    notificationAuthStatusReader: { .notDetermined }
                )
                .environmentObject(auth)
                .environmentObject(coordinator),
                size: .large,
                height: 1100
            )
            defer { hosted.tearDown() }

            let onCard7 = await pumpUntil(hosted) {
                vm.phase == .playingCard && vm.currentIndex == 6
                    && rectsById(in: hosted.host.view)["dailyGame12619.friendCardHeader"] != nil
            }
            XCTAssertTrue(onCard7, "Must land directly on standalone card 7")

            // Repeat delivery of the exact same link while STILL on card 7 keeps it intact.
            XCTAssertFalse(vm.routeToFriendCardIfEligible15273(link7))
            XCTAssertEqual(vm.currentIndex, 6)
            XCTAssertEqual(coordinator.pendingDailyFriendCardLink15273, link7)

            // Back to Play door before answering -> clears abandoned pending link and resets VM.
            coordinator.playDoorPath = []
            let returnedToDoor = await pumpUntil(hosted) {
                coordinator.pendingDailyFriendCardLink15273 == nil
                    && vm.activeFriendCardTargetIndex15273 == nil
                    && vm.currentIndex == 0
                    && vm.phase == .betCheckGate
                    && findButton(id: "playDoor14973.playToday", in: hosted.host.view) != nil
            }
            XCTAssertTrue(returnedToDoor, "Back to Play door must clear abandoned card 7 link and reset to opening prompt")

            // Tap inline "Play today's game" button.
            let playBtn = try XCTUnwrap(findButton(id: "playDoor14973.playToday", in: hosted.host.view))
            XCTAssertTrue(playBtn.accessibilityActivate())
            let openedNormalPrompt = await pumpUntil(hosted) {
                coordinator.playDoorPath == [.daily]
                    && vm.phase == .betCheckGate
                    && vm.currentIndex == 0
                    && vm.activeFriendCardTargetIndex15273 == nil
                    && rectsById(in: hosted.host.view)["dailyGame12619.betCheckCard"] != nil
            }
            XCTAssertTrue(openedNormalPrompt, "Inline Play today's game must open normal opening prompt")
            XCTAssertNil(rectsById(in: hosted.host.view)["dailyGame12619.friendCardHeader"])

            vm.selectBetCheck(.no)
            XCTAssertEqual(vm.phase, .playingCard)
            XCTAssertEqual(vm.currentIndex, 0)
        }

        // 2. Pinned "Play today's game" (compact AX5 viewport where PlayDoor pins the bar):
        //    card=13 slider (opening prompt already answered) -> Back -> tap pinned button opens normal Card 1.
        do {
            let coordinator = NavigationCoordinator()
            coordinator.dailyGameEnabledForTabRouting = true
            let auth = AuthManager()
            XCTAssertTrue(coordinator.handleURL(card13URL))

            let (defaults, suite) = makeDefaults("DoorPinnedAfterSlider13")
            defer { defaults.removePersistentDomain(forName: suite) }
            let tracker = DailyGameReturnPing12619(defaults: defaults, deliveryAllowed: { false })
            tracker.recordBetCheckAnswered()
            let vm = DailyGameViewModel12619(
                loader: { edition },
                tracker: tracker,
                runClockLoop: false,
                todayDayPT: edition.day
            )
            let hosted = mount(
                DailyGameTabHost12619(
                    vm: vm,
                    initialNotificationAuthorizationStatus: .notDetermined,
                    notificationAuthStatusReader: { .notDetermined }
                )
                .environmentObject(auth)
                .environmentObject(coordinator),
                size: .accessibility5,
                height: 700
            )
            defer { hosted.tearDown() }

            let onCard13 = await pumpUntil(hosted) {
                vm.phase == .playingCard && vm.currentIndex == 12
                    && rectsById(in: hosted.host.view)["dailyGame12619.chanceSlider"] != nil
            }
            XCTAssertTrue(onCard13, "Must land directly on standalone card 13 slider")

            coordinator.playDoorPath = []
            let returnedToDoor = await pumpUntil(hosted) {
                coordinator.pendingDailyFriendCardLink15273 == nil
                    && vm.activeFriendCardTargetIndex15273 == nil
                    && vm.currentIndex == 0
                    && vm.phase == .playingCard
                    && findButton(id: "playDoor14973.playToday", in: hosted.host.view) != nil
            }
            XCTAssertTrue(returnedToDoor, "Back to Play door must clear abandoned card 13 link and reset to Card 1")

            let pinnedBtn = try XCTUnwrap(findButton(id: "playDoor14973.playToday", in: hosted.host.view))
            XCTAssertTrue(pinnedBtn.accessibilityActivate())
            let openedCard1 = await pumpUntil(hosted) {
                coordinator.playDoorPath == [.daily]
                    && vm.phase == .playingCard
                    && vm.currentIndex == 0
                    && vm.activeFriendCardTargetIndex15273 == nil
                    && rectsById(in: hosted.host.view)["dailyGame12619.chanceSlider"] == nil
            }
            XCTAssertTrue(openedCard1, "Pinned Play today's game must open normal Card 1 without slider")
            XCTAssertNil(rectsById(in: hosted.host.view)["dailyGame12619.friendCardHeader"])
        }

        // 3. Direct programmatic push `coordinator.playDoorPath = [.daily]` after Back also opens normal Card 1,
        //    and genuine saved in-progress / completed runs remain completely untouched.
        do {
            let coordinator = NavigationCoordinator()
            coordinator.dailyGameEnabledForTabRouting = true
            let auth = AuthManager()
            XCTAssertTrue(coordinator.handleURL(card7URL))

            let (defaults, suite) = makeDefaults("DoorProgrammaticAndSaved")
            defer { defaults.removePersistentDomain(forName: suite) }
            let tracker = DailyGameReturnPing12619(defaults: defaults, deliveryAllowed: { false })
            let vm = DailyGameViewModel12619(
                loader: { edition },
                tracker: tracker,
                runClockLoop: false,
                todayDayPT: edition.day
            )
            let hosted = mount(
                DailyGameTabHost12619(
                    vm: vm,
                    initialNotificationAuthorizationStatus: .notDetermined,
                    notificationAuthStatusReader: { .notDetermined }
                )
                .environmentObject(auth)
                .environmentObject(coordinator),
                size: .large,
                height: 1100
            )
            defer { hosted.tearDown() }

            let onCard7Prog = await awaitWaitForCard7(hosted: hosted, vm: vm)
            XCTAssertTrue(onCard7Prog)
            coordinator.playDoorPath = []
            await hosted.layout(loops: 4)
            coordinator.playDoorPath = [.daily]
            let openedPrompt = await pumpUntil(hosted) {
                coordinator.pendingDailyFriendCardLink15273 == nil
                    && vm.activeFriendCardTargetIndex15273 == nil
                    && vm.currentIndex == 0
                    && vm.phase == .betCheckGate
            }
            XCTAssertTrue(openedPrompt, "Programmatic [.daily] push after Back must open normal opening prompt")

            // Saved in-progress run stays intact through Back -> Play today's game.
            vm.seedForTesting(edition, startAtIndex: 2, answers: [1, 0], phase: .playingCard, betCheckCompletedOnDevice: true)
            coordinator.playDoorPath = []
            await hosted.layout(loops: 4)
            coordinator.playDoorPath = [.daily]
            await hosted.layout(loops: 4)
            XCTAssertEqual(vm.currentIndex, 2)
            XCTAssertEqual(vm.answers, [1, 0])
            XCTAssertEqual(vm.phase, .playingCard)

            // Saved finished run stays intact through Back -> Play today's game.
            vm.seedForTesting(edition, startAtIndex: 14, answers: Array(repeating: 0, count: 15), phase: .finished, betCheckCompletedOnDevice: true)
            coordinator.playDoorPath = []
            await hosted.layout(loops: 4)
            coordinator.playDoorPath = [.daily]
            await hosted.layout(loops: 4)
            XCTAssertEqual(vm.phase, .finished)
        }
    }

    private func awaitWaitForCard7(hosted: HostedWindow, vm: DailyGameViewModel12619) async -> Bool {
        await pumpUntil(hosted) {
            vm.phase == .playingCard && vm.currentIndex == 6
        }
    }

    func testPlayTabHostPostAnswerFriendLinkTransitionMatrix() async throws {
        let edition = try makeFifteenCardEditionWithLaterTap()
        let yesterday = "2026-12-19"
        let card7URL = try XCTUnwrap(URL(string: "https://www.bainluck.com/guess?day=\(edition.day)&card=7&ask=3"))
        let card13URL = try XCTUnwrap(URL(string: "https://www.bainluck.com/guess?day=\(edition.day)&card=13&ask=90"))
        let groupURL = try XCTUnwrap(URL(string: "https://www.bainluck.com/guess?group=crew15273&day=\(edition.day)"))
        let yesterdayCard7URL = try XCTUnwrap(URL(string: "https://www.bainluck.com/guess?day=\(yesterday)&card=7&ask=3"))

        // Helper: open standalone card A, lock in answer, wait for reveal comparison & pending link consumption.
        func openAndAnswerStandalone(
            url: URL,
            expectedIndex: Int,
            isSlider: Bool,
            betCheckAnswered: Bool,
            tag: String
        ) async throws -> (NavigationCoordinator, AuthManager, DailyGameViewModel12619, HostedWindow, UserDefaults, String) {
            let coordinator = NavigationCoordinator()
            coordinator.dailyGameEnabledForTabRouting = true
            let auth = AuthManager()
            XCTAssertTrue(coordinator.handleURL(url))
            let (defaults, suite) = makeDefaults(tag)
            let tracker = DailyGameReturnPing12619(defaults: defaults, deliveryAllowed: { false })
            if betCheckAnswered {
                tracker.recordBetCheckAnswered()
            }
            let vm = DailyGameViewModel12619(
                loader: { edition },
                tracker: tracker,
                runClockLoop: false,
                todayDayPT: edition.day
            )
            let hosted = mount(
                DailyGameTabHost12619(
                    vm: vm,
                    initialNotificationAuthorizationStatus: .notDetermined,
                    notificationAuthStatusReader: { .notDetermined }
                )
                .environmentObject(auth)
                .environmentObject(coordinator),
                size: .large,
                height: 1100
            )
            let landed = await pumpUntil(hosted) {
                vm.phase == .playingCard && vm.currentIndex == expectedIndex
            }
            XCTAssertTrue(landed, "[\(tag)] Expected standalone card index \(expectedIndex)")
            if isSlider {
                vm.updateSliderGuess(30)
            } else {
                vm.selectTapOption(2)
            }
            vm.lockInCurrentAnswer()
            let revealed = await pumpUntil(hosted) {
                if case .revealedCard(let rev) = vm.phase {
                    return rev.cardIndex == expectedIndex
                        && rectsById(in: hosted.host.view)["dailyGame12619.friendCardComparison"] != nil
                        && coordinator.pendingDailyFriendCardLink15273 == nil
                }
                return false
            }
            XCTAssertTrue(revealed, "[\(tag)] Reveal comparison must appear and consume link A")
            XCTAssertTrue(vm.answers.isEmpty, "[\(tag)] Standalone answer must not populate regular answers")
            return (coordinator, auth, vm, hosted, defaults, suite)
        }

        // 1a. Answered card=13 slider -> Back -> link B (card=7 tap) -> interactive card 7 + comparison on answer.
        do {
            let (coord, _, vm, hosted, defaults, suite) = try await openAndAnswerStandalone(
                url: card13URL, expectedIndex: 12, isSlider: true, betCheckAnswered: false, tag: "Matrix1a_13Back7"
            )
            defer { hosted.tearDown(); defaults.removePersistentDomain(forName: suite) }
            coord.playDoorPath = []
            let backCleared = await pumpUntil(hosted) {
                vm.activeFriendCardTargetIndex15273 == nil && vm.currentIndex == 0 && vm.phase == .betCheckGate
            }
            XCTAssertTrue(backCleared, "Back from answered standalone reveal must reset to opening prompt")

            XCTAssertTrue(coord.handleURL(card7URL))
            let onCard7 = await pumpUntil(hosted) {
                vm.phase == .playingCard && vm.currentIndex == 6
                    && rectsById(in: hosted.host.view)["dailyGame12619.friendCardHeader"] != nil
            }
            XCTAssertTrue(onCard7, "Opening link B (card=7) after Back from answered card=13 must open interactive card 7")
            vm.selectTapOption(2)
            vm.lockInCurrentAnswer()
            let revealed7 = await pumpUntil(hosted) {
                rectsById(in: hosted.host.view)["dailyGame12619.friendCardComparison"] != nil
                    && coord.pendingDailyFriendCardLink15273 == nil
            }
            XCTAssertTrue(revealed7, "Card 7 reveal must show its comparison and consume link B")
            let text7 = DailyGameAXTreeCall227.collectScrollAwareStrings(in: hosted.host).joined(separator: " | ")
            XCTAssertTrue(text7.contains("Friend said 85%. You got it. Your friend didn't."), "Got: \(text7)")
        }

        // 1b. Reversed: answered card=7 tap -> Back -> link B (card=13 slider).
        do {
            let (coord, _, vm, hosted, defaults, suite) = try await openAndAnswerStandalone(
                url: card7URL, expectedIndex: 6, isSlider: false, betCheckAnswered: true, tag: "Matrix1b_7Back13"
            )
            defer { hosted.tearDown(); defaults.removePersistentDomain(forName: suite) }
            coord.playDoorPath = []
            let backCleared = await pumpUntil(hosted) {
                vm.activeFriendCardTargetIndex15273 == nil && vm.currentIndex == 0 && vm.phase == .playingCard
            }
            XCTAssertTrue(backCleared)
            XCTAssertTrue(coord.handleURL(card13URL))
            let onCard13 = await pumpUntil(hosted) {
                vm.phase == .playingCard && vm.currentIndex == 12
                    && rectsById(in: hosted.host.view)["dailyGame12619.chanceSlider"] != nil
            }
            XCTAssertTrue(onCard13, "Opening card=13 slider after Back from answered card=7 must open interactive card 13")
        }

        // 2a. Answered card=13 slider -> DIRECT link B (card=7 tap) WITHOUT Back.
        do {
            let (coord, _, vm, hosted, defaults, suite) = try await openAndAnswerStandalone(
                url: card13URL, expectedIndex: 12, isSlider: true, betCheckAnswered: false, tag: "Matrix2a_13Direct7"
            )
            defer { hosted.tearDown(); defaults.removePersistentDomain(forName: suite) }
            XCTAssertTrue(coord.handleURL(card7URL))
            let onCard7 = await pumpUntil(hosted) {
                vm.phase == .playingCard && vm.currentIndex == 6
                    && rectsById(in: hosted.host.view)["dailyGame12619.friendCardHeader"] != nil
            }
            XCTAssertTrue(onCard7, "Direct link B (card=7) from answered card=13 reveal must open card 7 immediately")
            vm.selectTapOption(2)
            vm.lockInCurrentAnswer()
            let revealed7 = await pumpUntil(hosted) {
                rectsById(in: hosted.host.view)["dailyGame12619.friendCardComparison"] != nil
                    && coord.pendingDailyFriendCardLink15273 == nil
            }
            XCTAssertTrue(revealed7)
            let text7 = DailyGameAXTreeCall227.collectScrollAwareStrings(in: hosted.host).joined(separator: " | ")
            XCTAssertTrue(text7.contains("Friend said 85%. You got it. Your friend didn't."), "Got: \(text7)")
        }

        // 2b. Reversed: answered card=7 tap -> DIRECT link B (card=13 slider) WITHOUT Back.
        do {
            let (coord, _, vm, hosted, defaults, suite) = try await openAndAnswerStandalone(
                url: card7URL, expectedIndex: 6, isSlider: false, betCheckAnswered: true, tag: "Matrix2b_7Direct13"
            )
            defer { hosted.tearDown(); defaults.removePersistentDomain(forName: suite) }
            XCTAssertTrue(coord.handleURL(card13URL))
            let onCard13 = await pumpUntil(hosted) {
                vm.phase == .playingCard && vm.currentIndex == 12
                    && rectsById(in: hosted.host.view)["dailyGame12619.chanceSlider"] != nil
            }
            XCTAssertTrue(onCard13, "Direct link B (card=13) from answered card=7 reveal must open card 13 immediately")
            vm.updateSliderGuess(30)
            vm.lockInCurrentAnswer()
            let revealed13 = await pumpUntil(hosted) {
                rectsById(in: hosted.host.view)["dailyGame12619.friendCardComparison"] != nil
                    && coord.pendingDailyFriendCardLink15273 == nil
            }
            XCTAssertTrue(revealed13)
            let text13 = DailyGameAXTreeCall227.collectScrollAwareStrings(in: hosted.host).joined(separator: " | ")
            XCTAssertTrue(text13.contains("Friend said 90%. You were closer."), "Got: \(text13)")
        }

        // 3. Answered standalone A -> Back -> "Play today's game" -> normal Card 1 (or opening prompt).
        do {
            let (coord, _, vm, hosted, defaults, suite) = try await openAndAnswerStandalone(
                url: card13URL, expectedIndex: 12, isSlider: true, betCheckAnswered: false, tag: "Matrix3_BackPlayToday"
            )
            defer { hosted.tearDown(); defaults.removePersistentDomain(forName: suite) }
            coord.playDoorPath = []
            let atDoor = await pumpUntil(hosted) {
                findButton(id: "playDoor14973.playToday", in: hosted.host.view) != nil
                    && vm.activeFriendCardTargetIndex15273 == nil
            }
            XCTAssertTrue(atDoor)
            let btn = try XCTUnwrap(findButton(id: "playDoor14973.playToday", in: hosted.host.view))
            XCTAssertTrue(btn.accessibilityActivate())
            let openedNormal = await pumpUntil(hosted) {
                coord.playDoorPath == [.daily] && vm.phase == .betCheckGate && vm.currentIndex == 0
            }
            XCTAssertTrue(openedNormal, "Play today's game after answered standalone reveal + Back must open normal opening prompt")
        }

        // 4. Answered standalone A -> Back -> group invite -> normal group Card 1 (and direct without Back).
        do {
            let (coord, _, vm, hosted, defaults, suite) = try await openAndAnswerStandalone(
                url: card7URL, expectedIndex: 6, isSlider: false, betCheckAnswered: true, tag: "Matrix4a_BackGroup"
            )
            defer { hosted.tearDown(); defaults.removePersistentDomain(forName: suite) }
            coord.playDoorPath = []
            let backCleared = await pumpUntil(hosted) {
                vm.activeFriendCardTargetIndex15273 == nil && vm.currentIndex == 0 && vm.phase == .playingCard
            }
            XCTAssertTrue(backCleared)
            XCTAssertTrue(coord.handleURL(groupURL))
            let onGroupCard1 = await pumpUntil(hosted) {
                coord.activeDailyGameGroupCode == "crew15273"
                    && vm.activeFriendCardTargetIndex15273 == nil
                    && vm.currentIndex == 0
                    && vm.phase == .playingCard
            }
            XCTAssertTrue(onGroupCard1)
        }
        do {
            let (coord, _, vm, hosted, defaults, suite) = try await openAndAnswerStandalone(
                url: card13URL, expectedIndex: 12, isSlider: true, betCheckAnswered: true, tag: "Matrix4b_DirectGroup"
            )
            defer { hosted.tearDown(); defaults.removePersistentDomain(forName: suite) }
            XCTAssertTrue(coord.handleURL(groupURL))
            let onGroupCard1 = await pumpUntil(hosted) {
                coord.activeDailyGameGroupCode == "crew15273"
                    && vm.activeFriendCardTargetIndex15273 == nil
                    && vm.currentIndex == 0
                    && vm.phase == .playingCard
            }
            XCTAssertTrue(onGroupCard1, "Direct group invite from answered standalone reveal must reset to normal group Card 1")
        }

        // 5. Answered standalone A -> Back -> yesterday/invalid link -> normal Card 1, zero comparison.
        do {
            let (coord, _, vm, hosted, defaults, suite) = try await openAndAnswerStandalone(
                url: card13URL, expectedIndex: 12, isSlider: true, betCheckAnswered: true, tag: "Matrix5_BackYesterday"
            )
            defer { hosted.tearDown(); defaults.removePersistentDomain(forName: suite) }
            coord.playDoorPath = []
            let backCleared = await pumpUntil(hosted) {
                vm.activeFriendCardTargetIndex15273 == nil && vm.currentIndex == 0 && vm.phase == .playingCard
            }
            XCTAssertTrue(backCleared)
            XCTAssertTrue(coord.handleURL(yesterdayCard7URL))
            let onCard1 = await pumpUntil(hosted) {
                vm.activeFriendCardTargetIndex15273 == nil && vm.currentIndex == 0 && vm.phase == .playingCard
            }
            XCTAssertTrue(onCard1)
            vm.selectTapOption(0)
            vm.lockInCurrentAnswer()
            await hosted.layout(loops: 4)
            XCTAssertNil(rectsById(in: hosted.host.view)["dailyGame12619.friendCardComparison"])
        }

        // 6. Real saved in-progress and finished 15-card runs remain completely protected.
        do {
            let link7 = DailyFriendCardLink15273(day: edition.day, cardNumber: 7, cardIndex: 6, ask: 3)
            let link13 = DailyFriendCardLink15273(day: edition.day, cardNumber: 13, cardIndex: 12, ask: 90)
            let (defaults, suite) = makeDefaults("Matrix6_SavedProtection")
            defer { defaults.removePersistentDomain(forName: suite) }
            let tracker = DailyGameReturnPing12619(defaults: defaults, deliveryAllowed: { false })
            let vmInProg = DailyGameViewModel12619(tracker: tracker, runClockLoop: false)
            vmInProg.seedForTesting(edition, startAtIndex: 2, answers: [1, 0], phase: .playingCard, betCheckCompletedOnDevice: true)
            XCTAssertFalse(vmInProg.resetStandaloneFriendCardToStart15273())
            XCTAssertFalse(vmInProg.routeToFriendCardIfEligible15273(link7))
            XCTAssertFalse(vmInProg.routeToFriendCardIfEligible15273(link13))
            XCTAssertEqual(vmInProg.currentIndex, 2)
            XCTAssertEqual(vmInProg.answers, [1, 0])

            let vmDone = DailyGameViewModel12619(tracker: tracker, runClockLoop: false)
            vmDone.seedForTesting(edition, startAtIndex: 14, answers: Array(repeating: 0, count: 15), phase: .finished, betCheckCompletedOnDevice: true)
            XCTAssertFalse(vmDone.resetStandaloneFriendCardToStart15273())
            XCTAssertFalse(vmDone.routeToFriendCardIfEligible15273(link7))
            XCTAssertEqual(vmDone.phase, .finished)
        }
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

            if size == .large {
                await hosted.layout(loops: 4)
                exportRenderIfRequested(host: hosted.host, filename: "call-sheet-15273-finished-390.png", maxHeight: 1100)
            }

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
