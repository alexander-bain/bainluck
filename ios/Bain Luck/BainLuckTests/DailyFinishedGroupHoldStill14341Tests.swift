import SwiftUI
import UIKit
import XCTest
@testable import Bain_Luck

/// `#14341` ("Screens hold still"): Finished Daily result screen holds still when
/// delayed group & public boards resolve (winner, non-winner, and 1-player group).
///
/// Covers:
/// - `pureLuckBeatSentence` & `nextCardsHoursLine` above `totalsSummaryRow` hold fixed Y (`0pt`).
/// - Reserved `postResultBoardContextLine` slot holds `Your group` at fixed Y (`0pt`).
/// - `DailyGameGroupBoardCard12619` reserves subtitle & `minStateContentHeight` across loading/loaded (`0pt`).
/// - `DailyGameCrownOfferCard640A` sits at the bottom after `moreDetails` so winning a group shifts nothing above (`0pt`).
@MainActor
final class DailyFinishedGroupHoldStill14341Tests: XCTestCase {

    private final class HostedWindow {
        let window: UIWindow
        let host: UIViewController

        init(window: UIWindow, host: UIViewController) {
            self.window = window
            self.host = host
        }

        func layout(loops: Int = 5) async {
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

    override func setUp() async throws {
        try await super.setUp()
        DailyGameAXTreeCall227.ensureAutomationEnabled()
    }

    private func mount<V: View>(_ view: V, width: CGFloat = 390, height: CGFloat = 2400, size: DynamicTypeSize = .large) -> HostedWindow {
        let bounds = CGRect(x: 0, y: 0, width: width, height: height)
        let scene = UIApplication.shared.connectedScenes.compactMap { $0 as? UIWindowScene }.first
        let window = scene.map { UIWindow(windowScene: $0) } ?? UIWindow(frame: bounds)
        window.frame = bounds
        window.overrideUserInterfaceStyle = .light
        let host = hostForMeasurement(
            view
                .environment(\.colorScheme, .light)
                .environment(\.horizontalSizeClass, .compact)
                .frame(width: width, height: height),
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

    private func rectsById(in root: UIView) -> [String: CGRect] {
        var result: [String: CGRect] = [:]
        var visited = Set<ObjectIdentifier>()

        func walk(_ obj: NSObject) {
            let oid = ObjectIdentifier(obj)
            guard visited.insert(oid).inserted else { return }

            let ident: String = (obj as? UIAccessibilityIdentification)?.accessibilityIdentifier
                ?? {
                    let sel = NSSelectorFromString("accessibilityIdentifier")
                    guard obj.responds(to: sel) else { return nil }
                    return obj.perform(sel)?.takeUnretainedValue() as? String
                }() ?? ""
            let cleanId = ident.trimmingCharacters(in: .whitespacesAndNewlines)
            if !cleanId.isEmpty {
                let frame = (obj as? UIView).map { $0.convert($0.bounds, to: nil) } ?? obj.accessibilityFrame
                if frame.width > 1, frame.height > 1, result[cleanId] == nil {
                    result[cleanId] = frame
                }
            }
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
        return result
    }

    private func makeDefaults() -> UserDefaults {
        let suite = "bainluck.dailyFinished14341.\(UUID().uuidString)"
        let d = UserDefaults(suiteName: suite)!
        d.removePersistentDomain(forName: suite)
        addTeardownBlock { d.removePersistentDomain(forName: suite) }
        return d
    }

    private func makeEdition() throws -> DailyGameEdition12619 {
        let day = DailyGameBadge625A.pacificDayString()
        let json = """
        {
          "day": "\(day)",
          "today_day": "\(day)",
          "is_today": true,
          "edition_code": "K9",
          "frozen_at": "\(day)T14:00:00Z",
          "pack": {
            "id": "\(day)",
            "code": "K9",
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
              {"id":"e1","kind":"side","flavor":"side","ours":false,"topic":"Sports","emoji":"⚽","extras":["🥅"],"prompt":"Home side wins opening match","short":"Home opener","context":"Fixture line.","answer":24},
              {"id":"m1","kind":"four","flavor":"four","ours":false,"topic":"Sports","emoji":"⛳","extras":["🏆"],"prompt":"Player wins tournament","short":"Golf open","context":"Odds.","answer":15,"options":[7,15,28,42]},
              {"id":"h1","kind":"chance","flavor":"straight","ours":false,"topic":"Sports","emoji":"🏒","extras":["🥅"],"prompt":"Home club reaches playoffs","short":"Playoffs","context":"Standings.","answer":64}
            ]
          }
        }
        """
        return try JSONDecoder().decode(DailyGameEdition12619.self, from: Data(json.utf8))
    }

    private func verifyFinishedGroupHoldsStill(
        entries: [DailyGameGroupBoardEntry12619],
        scenario: String,
        size: DynamicTypeSize = .large
    ) async throws {
        let edition = try makeEdition()
        let defaults = makeDefaults()
        let store = DailyGameGroupStore12619(defaults: defaults)
        store.saveBoardName("Maya")
        store.saveKeptGroupCode("crew14341")
        store.recordSubmitted(groupCode: "crew14341", dayPT: edition.day, nickname: "Maya", entryId: 101)
        let tracker = DailyGameReturnPing12619(defaults: defaults, deliveryAllowed: { false })

        let gate = Gate()
        let groupVM = DailyGameGroupBoardViewModel12619(loader: { _, _ in
            await gate.wait()
            return DailyGameGroupBoardResponse12619(
                day: edition.day,
                editionCode: edition.editionCode,
                groupCode: "crew14341",
                entries: entries
            )
        })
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
                totalCount: max(entries.count, 1),
                page: 1,
                pageSize: 20,
                totalPages: 1,
                entries: [],
                me: DailyGamePublicBoardEntry12619(entryId: 101, rank: 1, nickname: "Maya", points: 190),
                pureLuck: DailyGamePublicBoardPureLuck12619(rank: 2, points: 120, stepPoints: [30, 30, 60], stepLabels: ["30", "30", "60"])
            )
        })

        let gameVM = DailyGameViewModel12619(tracker: tracker, runClockLoop: false)
        gameVM.seedForTesting(edition, startAtIndex: 2, answers: [0, 1, 64], phase: .finished)

        let hosted = mount(
            NavigationStack {
                DailyGameView12619(
                    vm: gameVM,
                    isSignedIn: false,
                    playerName: "Maya",
                    groupCode: "crew14341",
                    groupBoardVM: groupVM,
                    groupStore: store,
                    publicBoardVM: pubVM
                )
            },
            width: 390,
            height: size.isAccessibilitySize ? 4200 : 2400,
            size: size
        )
        defer { hosted.tearDown() }

        await hosted.layout()

        let trackedIds = [
            "dailyGame12619.pureLuckBeatSentence",
            "dailyGame12619.nextCardsHoursLine",
            "dailyGame12619.challengeHero",
            "dailyGame12619.groupBoard",
            "dailyGame12619.dayRankSlot",
            "dailyGame12619.yourCardsPanel",
            "dailyGame15642.statsSlot.signInAsk",
            "dailyGame15642.comeBackAskCard",
            "dailyGame15642.whatBainLuckIsCard",
            "dailyGame12619.moreDetails",
        ]

        let beforeMap = rectsById(in: hosted.host.view)
        var beforeRects: [String: CGRect] = [:]
        for id in trackedIds {
            beforeRects[id] = try XCTUnwrap(
                beforeMap[id],
                "[\(scenario)] Missing \(id) before board load (keys: \(beforeMap.keys.sorted()))"
            )
        }

        gate.open()
        try? await Task.sleep(for: .milliseconds(250))
        await hosted.layout()

        let afterMap = rectsById(in: hosted.host.view)
        for id in trackedIds {
            let afterRect = try XCTUnwrap(
                afterMap[id],
                "[\(scenario)] Missing \(id) after board load"
            )
            let before = try XCTUnwrap(beforeRects[id])
            // `dayRankSlot` centers an 18pt static Text vertically inside its fixed 44pt slot.
            if id == "dailyGame12619.dayRankSlot" {
                XCTAssertEqual(
                    afterRect.midY,
                    before.midY,
                    accuracy: 1.0,
                    "[\(scenario)] \(id) center shifted from \(before.midY) to \(afterRect.midY) when group board finished loading"
                )
            } else {
                XCTAssertEqual(
                    afterRect.minY,
                    before.minY,
                    accuracy: 1.0,
                    "[\(scenario)] \(id) shifted from \(before.minY) to \(afterRect.minY) when group board finished loading"
                )
            }
        }
    }

    func testFinishedGroupBoardWinnerNonWinnerAndSoloHoldStillAcrossLoad() async throws {
        try await verifyFinishedGroupHoldsStill(
            entries: [
                DailyGameGroupBoardEntry12619(entryId: 101, nickname: "Maya", points: 190, stepPoints: [40, 60, 90], stepLabels: ["40", "60", "90"], totalTimeSeconds: 30),
                DailyGameGroupBoardEntry12619(entryId: 102, nickname: "Devon", points: 165, stepPoints: [30, 50, 85], stepLabels: ["30", "50", "85"], totalTimeSeconds: 40),
                DailyGameGroupBoardEntry12619(entryId: 103, nickname: "Quinn", points: 150, stepPoints: [30, 45, 75], stepLabels: ["30", "45", "75"], totalTimeSeconds: 45),
            ],
            scenario: "3-player winner"
        )

        try await verifyFinishedGroupHoldsStill(
            entries: [
                DailyGameGroupBoardEntry12619(entryId: 101, nickname: "Maya", points: 190, stepPoints: [40, 60, 90], stepLabels: ["40", "60", "90"], totalTimeSeconds: 30),
                DailyGameGroupBoardEntry12619(entryId: 102, nickname: "Devon", points: 215, stepPoints: [45, 70, 100], stepLabels: ["45", "70", "100"], totalTimeSeconds: 28),
                DailyGameGroupBoardEntry12619(entryId: 103, nickname: "Quinn", points: 150, stepPoints: [30, 45, 75], stepLabels: ["30", "45", "75"], totalTimeSeconds: 45),
            ],
            scenario: "3-player non-winner"
        )

        try await verifyFinishedGroupHoldsStill(
            entries: [
                DailyGameGroupBoardEntry12619(entryId: 101, nickname: "Maya", points: 190, stepPoints: [40, 60, 90], stepLabels: ["40", "60", "90"], totalTimeSeconds: 30),
            ],
            scenario: "1-player solo in group"
        )
    }
}
