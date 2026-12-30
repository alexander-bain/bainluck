import SwiftUI
import UIKit
import XCTest
@testable import Bain_Luck

/// Guards the native Daily finished-screen leaderboard hierarchy:
/// - Pure solo players (`activeGroupBoardCode == nil`) and players with a stale/solo saved group
///   code (`< 2` distinct human entries, not pending join) see "Everyone today" expanded right in
///   Section 3 without scrolling or tapping "More details", and never see a lonely 1-person
///   "Your group" card.
/// - Background group board syncing stays active for a saved group code so when a second human
///   joins and posts a score, "Your group" automatically surfaces with both humans.
/// - Active 2+ human groups keep "Your group" at the top of Section 3 with a 1-tap inline
///   "Everyone today" toggle directly beneath it, never mounting duplicate public board tables.
@MainActor
final class DailyGameFinishedLeaderboardHierarchyTests: XCTestCase {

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

    private final class MutableGroupBoardSource: @unchecked Sendable {
        private let lock = NSLock()
        private var entries: [DailyGameGroupBoardEntry12619]
        private(set) var loadCount = 0

        init(entries: [DailyGameGroupBoardEntry12619]) {
            self.entries = entries
        }

        func setEntries(_ next: [DailyGameGroupBoardEntry12619]) {
            lock.withLock { entries = next }
        }

        func fetch() -> [DailyGameGroupBoardEntry12619] {
            lock.withLock {
                loadCount += 1
                return entries
            }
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

    override func setUp() async throws {
        try await super.setUp()
        DailyGameAXTreeCall227.ensureAutomationEnabled()
    }

    private func makeEdition() throws -> DailyGameEdition12619 {
        let day = DailyGameBadge625A.pacificDayString(for: Date())
        let json = """
        {
          "day": "\(day)",
          "today_day": "\(day)",
          "is_today": true,
          "edition_code": "H1",
          "frozen_at": "\(day)T14:00:00Z",
          "pack": {
            "id": "\(day)",
            "code": "H1",
            "asOf": "Thu Dec 10, 6:00 AM PT",
            "perRound": 1,
            "steps": [
              {"name": "Easy", "how": "Pick higher or lower."},
              {"name": "Medium", "how": "Pick one of four."},
              {"name": "Hard", "how": "Slide to the number."}
            ],
            "coinTaps": [0, 0, null],
            "topics": ["Sports"],
            "cards": [
              {"id":"h1","kind":"side","flavor":"side","ours":false,"topic":"Sports","emoji":"⚽","extras":["🥅"],"prompt":"Home side wins opening match","short":"Home opener","context":"Fixture line.","answer":24},
              {"id":"h2","kind":"four","flavor":"four","ours":false,"topic":"Sports","emoji":"⛳","extras":["🏆"],"prompt":"Player wins tournament","short":"Golf open","context":"Odds.","answer":15,"options":[7,15,28,42]},
              {"id":"h3","kind":"chance","flavor":"straight","ours":false,"topic":"Sports","emoji":"🏒","extras":["🥅"],"prompt":"Home club reaches playoffs","short":"Playoffs","context":"Standings.","answer":64}
            ]
          }
        }
        """
        return try JSONDecoder().decode(DailyGameEdition12619.self, from: Data(json.utf8))
    }

    private func makeDefaults(_ tag: String) -> (UserDefaults, String) {
        let suite = "DailyHierarchy.\(tag).\(UUID().uuidString)"
        let defaults = UserDefaults(suiteName: suite)!
        defaults.removePersistentDomain(forName: suite)
        return (defaults, suite)
    }

    private func makePublicBoard(edition: DailyGameEdition12619) -> DailyGamePublicBoardResponse12619 {
        DailyGamePublicBoardResponse12619(
            day: edition.day,
            editionCode: edition.editionCode,
            steps: [
                DailyGamePublicBoardStep12619(name: "Easy"),
                DailyGamePublicBoardStep12619(name: "Medium"),
                DailyGamePublicBoardStep12619(name: "Hard"),
            ],
            totalCount: 4,
            page: 1,
            pageSize: 20,
            totalPages: 1,
            entries: [
                DailyGamePublicBoardEntry12619(entryId: 202, rank: 1, nickname: "Devon", points: 200, stepPoints: [40, 60, 100], stepLabels: ["40", "60", "100"]),
                DailyGamePublicBoardEntry12619(entryId: 101, rank: 2, nickname: "Maya", points: 186, stepPoints: [40, 60, 86], stepLabels: ["40", "60", "86"]),
                DailyGamePublicBoardEntry12619(entryId: 203, rank: 3, nickname: "Nora", points: 150, stepPoints: [30, 50, 70], stepLabels: ["30", "50", "70"]),
                DailyGamePublicBoardEntry12619(entryId: 204, rank: 4, nickname: "Theo", points: 120, stepPoints: [20, 40, 60], stepLabels: ["20", "40", "60"]),
            ],
            me: DailyGamePublicBoardEntry12619(entryId: 101, rank: 2, nickname: "Maya", points: 186, stepPoints: [40, 60, 86], stepLabels: ["40", "60", "86"]),
            pureLuck: DailyGamePublicBoardPureLuck12619(rank: 5, points: 110, stepPoints: [20, 30, 60], stepLabels: ["20", "30", "60"])
        )
    }

    private func mount<V: View>(
        _ view: V,
        size: DynamicTypeSize,
        width: CGFloat = 390,
        height: CGFloat? = nil
    ) -> HostedWindow {
        let resolvedHeight = height ?? (size.isAccessibilitySize ? 3800 : 2400)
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

    private func countElements(identifiedBy targetId: String, in root: UIView) -> Int {
        var matches = Set<ObjectIdentifier>()
        walkAX(in: root) { obj in
            if identifier(of: obj) == targetId {
                matches.insert(ObjectIdentifier(obj))
            }
        }
        return matches.count
    }

    private func findButton(id targetId: String, labelContains: String? = nil, in root: UIView) -> NSObject? {
        var found: NSObject?
        walkAX(in: root) { obj in
            guard found == nil else { return }
            if identifier(of: obj) == targetId {
                found = obj
                return
            }
            if let needle = labelContains,
               obj.accessibilityTraits.contains(.button),
               let lbl = obj.accessibilityLabel,
               lbl.contains(needle) {
                found = obj
            }
        }
        return found
    }

    private func scrollAwareCardHeadingCount(in host: UIViewController) -> Int {
        DailyGameAXTreeCall227.collectScrollAwareStrings(in: host)
            .filter { $0 == "Everyone today" }
            .count
    }

    private func pumpUntil(
        _ hosted: HostedWindow,
        timeout: TimeInterval = 5.0,
        _ condition: () -> Bool
    ) async -> Bool {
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

    // MARK: - (a) Pure solo player (activeGroupBoardCode == nil)

    func testPureSoloPlayerSeesEveryoneTodayExpandedInSection3WithoutYourGroupCard() async throws {
        let edition = try makeEdition()
        for size in [DynamicTypeSize.large, DynamicTypeSize.accessibility5] {
            let label = size.isAccessibilitySize ? "AX5" : "390-default"
            let (defaults, suite) = makeDefaults("PureSolo.\(label)")
            defer { defaults.removePersistentDomain(forName: suite) }

            let tracker = DailyGameReturnPing12619(defaults: defaults, deliveryAllowed: { false })
            let store = DailyGameGroupStore12619(defaults: defaults)
            store.saveBoardName("Maya")
            let groupVM = DailyGameGroupBoardViewModel12619(loader: { code, _ in
                DailyGameGroupBoardResponse12619(day: edition.day, editionCode: edition.editionCode, groupCode: code, entries: [])
            })
            let pubResponse = makePublicBoard(edition: edition)
            let pubVM = DailyGamePublicBoardViewModel12619(loader: { _, _, _, _ in pubResponse })
            await pubVM.load(day: edition.day, page: 1, entryId: 101)

            let gameVM = DailyGameViewModel12619(tracker: tracker, runClockLoop: false)
            gameVM.seedForTesting(edition, startAtIndex: 2, answers: [0, 1, 64], phase: .finished)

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

            let settled = await pumpUntil(hosted) {
                let map = rectsById(in: hosted.host.view)
                return map["dailyGame.publicBoardCard"] != nil && map["dailyGame12619.moreDetails"] != nil
            }
            XCTAssertTrue(settled, "[\(label)] Pure solo player must see Everyone today immediately without tapping More details")

            let map = rectsById(in: hosted.host.view)
            XCTAssertNil(map["dailyGame12619.groupBoard"], "[\(label)] Pure solo player must not see a Your group card")
            let challengeRect = try XCTUnwrap(map["dailyGame12619.challengeHero"], "[\(label)] Send to a friend hero must stay accessible")
            let rankSlotRect = try XCTUnwrap(map["dailyGame12619.dayRankSlot"], "[\(label)] dayRankSlot must remain mounted")
            let publicRect = try XCTUnwrap(map["dailyGame.publicBoardCard"], "[\(label)] Everyone today must expand in Section 3")
            let placeRect = try XCTUnwrap(map["dailyGame.publicBoardPlace"], "[\(label)] Global rank summary must be visible immediately")
            let moreRect = try XCTUnwrap(map["dailyGame12619.moreDetails"], "[\(label)] More details toggle must sit below Section 3")

            XCTAssertLessThan(challengeRect.maxY, rankSlotRect.minY, "[\(label)] Send to a friend stays above Section 3")
            XCTAssertLessThan(rankSlotRect.maxY, publicRect.minY, "[\(label)] Everyone today sits immediately below dayRankSlot")
            XCTAssertLessThan(publicRect.maxY, moreRect.minY, "[\(label)] Everyone today sits above More details")
            XCTAssertLessThan(placeRect.minY, publicRect.maxY, "[\(label)] Rank banner renders inside Everyone today card")
            XCTAssertEqual(countElements(identifiedBy: "dailyGame.publicBoardCard", in: hosted.host.view), 1, "[\(label)] Exactly one Everyone today card")

            let strings = DailyGameAXTreeCall227.collectScrollAwareStrings(in: hosted.host).joined(separator: " | ")
            XCTAssertTrue(strings.contains("Everyone today"), "[\(label)] Expected Everyone today heading: \(strings)")
            XCTAssertTrue(strings.contains("Hide board"), "[\(label)] Toggle should offer Hide board when expanded: \(strings)")
            XCTAssertTrue(strings.contains("2nd of 4"), "[\(label)] Global rank must be visible: \(strings)")
            XCTAssertFalse(strings.contains("Your group"), "[\(label)] No Your group heading for pure solo")

            if !size.isAccessibilitySize {
                // Explicitly collapsing hides the card; expanding More details keeps only one card mounted.
                let toggle = try XCTUnwrap(findButton(id: "dailyGame12619.everyoneTodayLink", in: hosted.host.view))
                XCTAssertTrue(toggle.accessibilityActivate())
                let collapsed = await pumpUntil(hosted) {
                    rectsById(in: hosted.host.view)["dailyGame.publicBoardCard"] == nil
                }
                XCTAssertTrue(collapsed, "User must be able to collapse Everyone today in-session")

                let moreToggle = try XCTUnwrap(
                    findButton(id: "dailyGame12619.moreDetailsToggle", labelContains: "More details", in: hosted.host.view)
                        ?? DailyGameAXTreeCall227.element(in: hosted.host) { $0.contains("More details") }
                )
                XCTAssertTrue(moreToggle.accessibilityActivate())
                let reopenedInDetails = await pumpUntil(hosted) {
                    scrollAwareCardHeadingCount(in: hosted.host) == 1
                }
                XCTAssertTrue(reopenedInDetails, "Collapsing inline and opening More details must show exactly one Everyone today card")
            }
        }
    }

    // MARK: - (b) Stale/solo saved group code (1 human -> friend joins -> 2 humans)

    func testSoloSavedGroupSuppressesLonelyGroupCardAndSurfacesWhenSecondHumanJoins() async throws {
        let edition = try makeEdition()
        let selfOnly = [
            DailyGameGroupBoardEntry12619(entryId: 101, nickname: "Maya", points: 186, stepPoints: [40, 60, 86], stepLabels: ["40", "60", "86"], totalTimeSeconds: 30)
        ]
        let duplicateSameId = [
            DailyGameGroupBoardEntry12619(entryId: 101, nickname: "Maya", points: 186, stepPoints: [40, 60, 86], stepLabels: ["40", "60", "86"], totalTimeSeconds: 30),
            DailyGameGroupBoardEntry12619(entryId: 101, nickname: "Maya", points: 186, stepPoints: [40, 60, 86], stepLabels: ["40", "60", "86"], totalTimeSeconds: 30),
        ]
        let withFriend = [
            DailyGameGroupBoardEntry12619(entryId: 101, nickname: "Maya", points: 186, stepPoints: [40, 60, 86], stepLabels: ["40", "60", "86"], totalTimeSeconds: 30),
            DailyGameGroupBoardEntry12619(entryId: 202, nickname: "Devon", points: 200, stepPoints: [40, 60, 100], stepLabels: ["40", "60", "100"], totalTimeSeconds: 28),
        ]

        for size in [DynamicTypeSize.large, DynamicTypeSize.accessibility5] {
            let label = size.isAccessibilitySize ? "AX5" : "390-default"
            let (defaults, suite) = makeDefaults("SoloGroup.\(label)")
            defer { defaults.removePersistentDomain(forName: suite) }

            let tracker = DailyGameReturnPing12619(defaults: defaults, deliveryAllowed: { false })
            let store = DailyGameGroupStore12619(defaults: defaults)
            store.saveBoardName("Maya")
            store.saveKeptGroupCode("solo16961a")
            store.recordSubmitted(groupCode: "solo16961a", dayPT: edition.day, nickname: "Maya", entryId: 101)

            let source = MutableGroupBoardSource(entries: size.isAccessibilitySize ? selfOnly : duplicateSameId)
            let groupVM = DailyGameGroupBoardViewModel12619(loader: { code, _ in
                DailyGameGroupBoardResponse12619(
                    day: edition.day,
                    editionCode: edition.editionCode,
                    groupCode: code,
                    entries: source.fetch()
                )
            })
            let pubResponse = makePublicBoard(edition: edition)
            let pubVM = DailyGamePublicBoardViewModel12619(loader: { _, _, _, _ in pubResponse })
            await groupVM.load(groupCode: "solo16961a", day: edition.day)
            await pubVM.load(day: edition.day, page: 1, entryId: 101)

            let gameVM = DailyGameViewModel12619(tracker: tracker, runClockLoop: false)
            gameVM.seedForTesting(edition, startAtIndex: 2, answers: [0, 1, 64], phase: .finished)

            let hosted = mount(
                NavigationStack {
                    DailyGameView12619(
                        vm: gameVM,
                        isSignedIn: false,
                        playerName: "Maya",
                        groupCode: "solo16961a",
                        groupBoardVM: groupVM,
                        groupStore: store,
                        publicBoardVM: pubVM
                    )
                },
                size: size
            )
            defer { hosted.tearDown() }

            let soloReady = await pumpUntil(hosted) {
                let map = rectsById(in: hosted.host.view)
                return map["dailyGame.publicBoardCard"] != nil && map["dailyGame12619.moreDetails"] != nil
            }
            XCTAssertTrue(soloReady, "[\(label)] Stale/solo group code must show Everyone today immediately")
            let soloMap = rectsById(in: hosted.host.view)
            XCTAssertNil(soloMap["dailyGame12619.groupBoard"], "[\(label)] Lonely 1-human Your group card must be suppressed")
            let pubRect = try XCTUnwrap(soloMap["dailyGame.publicBoardCard"])
            let moreRect = try XCTUnwrap(soloMap["dailyGame12619.moreDetails"])
            XCTAssertLessThan(pubRect.maxY, moreRect.minY, "[\(label)] Everyone today renders in Section 3 above More details")

            // Friend joins the saved group code and posts a score; background reload surfaces Your group automatically.
            source.setEntries(withFriend)
            await groupVM.load(groupCode: "solo16961a", day: edition.day)
            let surfaced = await pumpUntil(hosted) {
                let map = rectsById(in: hosted.host.view)
                return map["dailyGame12619.groupBoard"] != nil && map["dailyGame.publicBoardCard"] == nil
            }
            XCTAssertTrue(surfaced, "[\(label)] Adding a 2nd distinct human must automatically surface Your group and collapse Everyone today to its 1-tap toggle")
            let groupStrings = DailyGameAXTreeCall227.collectScrollAwareStrings(in: hosted.host).joined(separator: " | ")
            XCTAssertTrue(groupStrings.contains("Your group"), "[\(label)] Expected Your group heading after friend joins: \(groupStrings)")
            XCTAssertTrue(groupStrings.contains("Devon"), "[\(label)] Expected friend Devon on Your group: \(groupStrings)")
            XCTAssertTrue(groupStrings.contains("See board"), "[\(label)] Expected 1-tap See board toggle beneath Your group: \(groupStrings)")
        }
    }

    // MARK: - (c) Active 2+ human group: inline 1-tap toggle + no duplicate public board tables

    func testActiveMultiPlayerGroupShowsYourGroupAndExpandsEveryoneTodayInlineWithoutDuplicates() async throws {
        let edition = try makeEdition()
        let twoHumans = [
            DailyGameGroupBoardEntry12619(entryId: 101, nickname: "Maya", points: 186, stepPoints: [40, 60, 86], stepLabels: ["40", "60", "86"], totalTimeSeconds: 30),
            DailyGameGroupBoardEntry12619(entryId: 202, nickname: "Devon", points: 200, stepPoints: [40, 60, 100], stepLabels: ["40", "60", "100"], totalTimeSeconds: 28),
        ]

        for size in [DynamicTypeSize.large, DynamicTypeSize.accessibility5] {
            let label = size.isAccessibilitySize ? "AX5" : "390-default"
            let (defaults, suite) = makeDefaults("MultiPlayer.\(label)")
            defer { defaults.removePersistentDomain(forName: suite) }

            let tracker = DailyGameReturnPing12619(defaults: defaults, deliveryAllowed: { false })
            let store = DailyGameGroupStore12619(defaults: defaults)
            store.saveBoardName("Maya")
            store.saveKeptGroupCode("crew16961b")
            store.recordSubmitted(groupCode: "crew16961b", dayPT: edition.day, nickname: "Maya", entryId: 101)

            let groupVM = DailyGameGroupBoardViewModel12619(loader: { code, _ in
                DailyGameGroupBoardResponse12619(day: edition.day, editionCode: edition.editionCode, groupCode: code, entries: twoHumans)
            })
            let pubResponse = makePublicBoard(edition: edition)
            let pubVM = DailyGamePublicBoardViewModel12619(loader: { _, _, _, _ in pubResponse })
            await groupVM.load(groupCode: "crew16961b", day: edition.day)
            await pubVM.load(day: edition.day, page: 1, entryId: 101)

            let gameVM = DailyGameViewModel12619(tracker: tracker, runClockLoop: false)
            gameVM.seedForTesting(edition, startAtIndex: 2, answers: [0, 1, 64], phase: .finished)

            let hosted = mount(
                NavigationStack {
                    DailyGameView12619(
                        vm: gameVM,
                        isSignedIn: false,
                        playerName: "Maya",
                        groupCode: "crew16961b",
                        groupBoardVM: groupVM,
                        groupStore: store,
                        publicBoardVM: pubVM,
                        initialMoreDetailsExpanded15642: true
                    )
                },
                size: size,
                height: size.isAccessibilitySize ? 5600 : 3800
            )
            defer { hosted.tearDown() }

            let ready = await pumpUntil(hosted) {
                let map = rectsById(in: hosted.host.view)
                return map["dailyGame12619.groupBoard"] != nil && map["dailyGame12619.everyoneTodayLink"] != nil
            }
            XCTAssertTrue(ready, "[\(label)] Active 2+ human group must show Your group and inline Everyone today toggle")
            let beforeMap = rectsById(in: hosted.host.view)
            let groupRect = try XCTUnwrap(beforeMap["dailyGame12619.groupBoard"])
            let rankSlotRect = try XCTUnwrap(beforeMap["dailyGame12619.dayRankSlot"])
            let moreRect = try XCTUnwrap(beforeMap["dailyGame12619.moreDetails"])
            XCTAssertLessThan(groupRect.maxY, rankSlotRect.minY, "[\(label)] Toggle sits directly beneath Your group")
            XCTAssertLessThan(rankSlotRect.maxY, moreRect.minY, "[\(label)] Toggle sits above More details")
            XCTAssertEqual(scrollAwareCardHeadingCount(in: hosted.host), 1, "[\(label)] When collapsed inline and More details open, exactly one Everyone today card renders")

            // 1-tap expand inline in Section 3 -> moves above More details and still never duplicates!
            let toggle = try XCTUnwrap(findButton(id: "dailyGame12619.everyoneTodayLink", in: hosted.host.view))
            XCTAssertTrue(toggle.accessibilityActivate())
            let expandedInline = await pumpUntil(hosted) {
                let map = rectsById(in: hosted.host.view)
                guard let pub = map["dailyGame.publicBoardCard"],
                      let more = map["dailyGame12619.moreDetails"] else { return false }
                return pub.maxY < more.minY
            }
            XCTAssertTrue(expandedInline, "[\(label)] 1-tap inline toggle must expand Everyone today in Section 3 above More details")
            XCTAssertEqual(
                scrollAwareCardHeadingCount(in: hosted.host),
                1,
                "[\(label)] Expanding inline while More details is open must not mount duplicate Everyone today tables"
            )
        }
    }

    // MARK: - Checker #8224800706: solo join-friend input & report confirmation persistence

    func testSoloSavedGroupKeepsJoinFriendInputAndSubmitAccessible() async throws {
        let edition = try makeEdition()
        let (defaults, suite) = makeDefaults("SoloJoin")
        defer { defaults.removePersistentDomain(forName: suite) }

        let tracker = DailyGameReturnPing12619(defaults: defaults, deliveryAllowed: { false })
        let store = DailyGameGroupStore12619(defaults: defaults)
        store.saveBoardName("Maya")
        store.saveKeptGroupCode("solo16981j")
        store.recordSubmitted(groupCode: "solo16981j", dayPT: edition.day, nickname: "Maya", entryId: 101)

        let selfOnly = [
            DailyGameGroupBoardEntry12619(entryId: 101, nickname: "Maya", points: 186, stepPoints: [40, 60, 86], stepLabels: ["40", "60", "86"], totalTimeSeconds: 30)
        ]
        let groupVM = DailyGameGroupBoardViewModel12619(loader: { code, _ in
            DailyGameGroupBoardResponse12619(day: edition.day, editionCode: edition.editionCode, groupCode: code, entries: selfOnly)
        })
        let pubResponse = makePublicBoard(edition: edition)
        let pubVM = DailyGamePublicBoardViewModel12619(loader: { _, _, _, _ in pubResponse })
        await groupVM.load(groupCode: "solo16981j", day: edition.day)
        await pubVM.load(day: edition.day, page: 1, entryId: 101)

        let gameVM = DailyGameViewModel12619(tracker: tracker, runClockLoop: false)
        gameVM.seedForTesting(edition, startAtIndex: 2, answers: [0, 1, 64], phase: .finished)

        let hosted = mount(
            NavigationStack {
                DailyGameView12619(
                    vm: gameVM,
                    isSignedIn: false,
                    playerName: "Maya",
                    groupCode: "solo16981j",
                    groupBoardVM: groupVM,
                    groupStore: store,
                    publicBoardVM: pubVM
                )
            },
            size: .large
        )
        defer { hosted.tearDown() }

        let ready = await pumpUntil(hosted) {
            let map = rectsById(in: hosted.host.view)
            return map["dailyGame.publicBoardCard"] != nil && map["dailyGame12619.groupBoard.joinInput"] != nil && map["dailyGame12619.groupBoard.joinSubmit"] != nil
        }
        XCTAssertTrue(ready, "Solo saved group must keep Paste friend's link or code and Join accessible")
        let map = rectsById(in: hosted.host.view)
        XCTAssertNil(map["dailyGame12619.groupBoard"], "Lonely 1-person Your group card must remain suppressed")
        let strings = DailyGameAXTreeCall227.collectScrollAwareStrings(in: hosted.host).joined(separator: " | ")
        XCTAssertTrue(strings.contains(DailyGameCopy12619.boardJoinHeading), "Expected join heading: \(strings)")
        XCTAssertTrue(strings.contains(DailyGameCopy12619.boardJoinCTA), "Expected Join button: \(strings)")
    }

    func testReportDroppingTwoPlayerGroupToOneKeepsReportedAndHiddenConfirmation() async throws {
        let edition = try makeEdition()
        let (defaults, suite) = makeDefaults("ReportCollapse")
        defer { defaults.removePersistentDomain(forName: suite) }

        let tracker = DailyGameReturnPing12619(defaults: defaults, deliveryAllowed: { false })
        let store = DailyGameGroupStore12619(defaults: defaults)
        store.saveBoardName("Maya")
        store.saveKeptGroupCode("crew16981r")
        store.recordSubmitted(groupCode: "crew16981r", dayPT: edition.day, nickname: "Maya", entryId: 101)

        let reportStore = DailyGameBoardReportedStore15010(defaults: defaults)
        let blockedStore = DailyGameBoardBlockedNamesStore15642(defaults: defaults)
        let reportController = DailyGameBoardReportController15010(
            store: reportStore,
            blockedStore: blockedStore,
            submitter: { entryId, req in
                DailyGameGuessEntryReportResponse15642(
                    status: "reported",
                    entryId: entryId,
                    day: req.day
                )
            }
        )

        let twoHumans = [
            DailyGameGroupBoardEntry12619(entryId: 101, nickname: "Maya", points: 186, stepPoints: [40, 60, 86], stepLabels: ["40", "60", "86"], totalTimeSeconds: 30),
            DailyGameGroupBoardEntry12619(entryId: 202, nickname: "Devon", points: 200, stepPoints: [40, 60, 100], stepLabels: ["40", "60", "100"], totalTimeSeconds: 28),
        ]
        let groupVM = DailyGameGroupBoardViewModel12619(loader: { code, _ in
            DailyGameGroupBoardResponse12619(day: edition.day, editionCode: edition.editionCode, groupCode: code, entries: twoHumans)
        })
        let pubResponse = makePublicBoard(edition: edition)
        let pubVM = DailyGamePublicBoardViewModel12619(loader: { _, _, _, _ in pubResponse })
        await groupVM.load(groupCode: "crew16981r", day: edition.day)
        await pubVM.load(day: edition.day, page: 1, entryId: 101)

        let gameVM = DailyGameViewModel12619(tracker: tracker, runClockLoop: false)
        gameVM.seedForTesting(edition, startAtIndex: 2, answers: [0, 1, 64], phase: .finished)

        let hosted = mount(
            NavigationStack {
                DailyGameView12619(
                    vm: gameVM,
                    isSignedIn: false,
                    playerName: "Maya",
                    groupCode: "crew16981r",
                    groupBoardVM: groupVM,
                    groupStore: store,
                    publicBoardVM: pubVM,
                    boardReportController: reportController
                )
            },
            size: .large
        )
        defer { hosted.tearDown() }

        let initialReady = await pumpUntil(hosted) {
            rectsById(in: hosted.host.view)["dailyGame12619.groupBoard"] != nil
        }
        XCTAssertTrue(initialReady, "2-player group must initially render Your group")

        await reportController.submitReport(
            day: edition.day,
            board: .group,
            groupCode: "crew16981r",
            entryId: 202
        )

        let collapsedWithConfirmation = await pumpUntil(hosted) {
            let map = rectsById(in: hosted.host.view)
            return map["dailyGame12619.groupBoard"] == nil
                && map["dailyGame.publicBoardCard"] != nil
                && map["dailyGame12619.groupBoard.reportConfirmed"] != nil
        }
        XCTAssertTrue(collapsedWithConfirmation, "Reporting the other player in a 2-player group must hide Your group, expand Everyone today, and keep Reported and hidden.")
        let strings = DailyGameAXTreeCall227.collectScrollAwareStrings(in: hosted.host).joined(separator: " | ")
        XCTAssertTrue(strings.contains(DailyGameCopy12619.boardReportConfirmed), "Expected Reported and hidden confirmation: \(strings)")
    }
}
